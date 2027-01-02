/** Sessionless merchant client for Node.js 22+. Keep tokens on the server. */
export type Mission = {
  mission_id: string;
  intent: string;
  status: "active" | "exhausted" | "expired" | "revoked";
  budget: string;
  spent: string;
  pending: string;
  remaining: string;
  remaining_paise: number;
  allowed_categories: string[];
  forbidden_categories: string[];
  expires_in_minutes: number;
  currency?: string;
  max_item_price?: string;
  confirm_over?: string;
};
export type Product = {
  sku: string;
  name: string;
  category: string;
  price_paise: number;
  price: string;
  rating: number | null;
  stock_left: number;
  currency?: string;
  description?: string;
  attributes?: Record<string, unknown>;
  compatible_with?: string[];
  policies?: Record<string, unknown>;
};
export type BasketItem = {sku: string; qty: number};
export type ProposalLine = BasketItem & {unit: string; line: string};
export type Proposal =
  | {decision: "PENDING"; approval_id: string; expires_in_seconds: number; total: string; lines: ProposalLine[]}
  | {decision: "REJECT"; reason: string; rule_id: string; hint?: string; total?: string; lines?: ProposalLine[]};
export type Approval = {
  approval_id: string;
  decision: "APPROVE" | "PENDING";
  items: BasketItem[];
  amount_paise: number;
  amount: string;
  expires_in_seconds: number;
  currency?: string;
};
export type Policy = {thesis: string; agent_cannot: string[]; rules: {id: string; summary: string}[]};
export type Order = {status: "PAID"; provider: "simulated"; order_id: string; amount_paise: number};
export type SearchOptions = {category?: string; maxPriceInr?: number; maxResults?: number};
export class Sellable {
  #token: string;
  #url: string;
  #id = 0;
  private constructor(token: string, url: string) {
    const u = new URL(url);
    if (!token || u.protocol !== "http:" || u.hostname !== "127.0.0.1" || u.pathname !== "/mcp" ||
        u.username || u.password || u.search || u.hash)
      throw new Error("Expected a private loopback merchant endpoint and agent token");
    this.#token = token;
    this.#url = url;
  }
  static async connect(token: string, url = "http://127.0.0.1:8795/mcp") {
    const client = new Sellable(token, url);
    await client.send("initialize", {protocolVersion:"2025-06-18", capabilities:{},
      clientInfo:{name:"sellable-typescript",version:"1"}});
    await client.send("notifications/initialized", {}, true);
    return client;
  }
  private async send(method: string, params: object, notify = false) {
    const id = notify ? undefined : ++this.#id;
    let response: Response;
    try {
      response = await fetch(this.#url, {method:"POST", redirect:"error",
        signal:AbortSignal.timeout(15000), headers:{Authorization:"Bearer "+this.#token,
          "Content-Type":"application/json", Accept:"application/json, text/event-stream"},
        body:JSON.stringify({jsonrpc:"2.0", id, method, params})});
    } catch (error) {
      // Only for a refused connection, where nothing was sent. After any other failure the
      // merchant may have acted on the request, so that error is left alone.
      if (error instanceof Error && (error.cause as {code?: unknown} | null | undefined)?.code === "ECONNREFUSED")
        throw new Error(`No merchant service is running at ${this.#url}. Start sellable-merchant and try again.`,
          {cause: error});
      throw error;
    }
    if (!response.ok) throw new Error("HTTP "+response.status);
    if (notify) return;
    let msg: any;

    try {
      msg = await response.json();
    } catch {
      throw new Error("Invalid merchant response");
    }

    const fallback = "Merchant request failed";

    if (!msg || typeof msg !== "object" || Array.isArray(msg) || msg.id !== id) {
      throw new Error("Invalid merchant response");
    }
    if (msg.error) {
      const message = msg.error.message;
      throw new Error(typeof message === "string" && message.trim() ? message : fallback);
    }
    if (msg.result?.isError) {
      const message = msg.result.structuredContent?.error;
      if (typeof message === "string" && message.trim()) throw new Error(message);
      const content = msg.result.content;
      if (Array.isArray(content)) {
        for (const block of content) {
          if (block?.type === "text" && typeof block.text === "string" && block.text.trim())
            throw new Error(block.text);
        }
      }
      throw new Error(fallback);
    }
    return msg.result;
  }
  async call<T>(name: string, args: object = {}): Promise<T> {
    const result = await this.send("tools/call", {name, arguments:args});

    if (
      !result ||
      typeof result !== "object" ||
      Array.isArray(result) ||
      !result.structuredContent ||
      typeof result.structuredContent !== "object" ||
      Array.isArray(result.structuredContent)
    ) {
      throw new Error("Invalid merchant response");
    }

    return result.structuredContent as T;
  }
  async missions() { return (await this.call<{missions:Mission[]}>("list_missions")).missions; }
  searchPage(query = "", cursor?: string, options: SearchOptions = {}) {
    const {category, maxPriceInr, maxResults} = options;
    return this.call<{count:number; results:Product[]; next_cursor?:string}>("search_catalog",
      {query, cursor, category, max_price_inr:maxPriceInr, max_results:maxResults});
  }
  async search(query = "", cursor?: string, options: SearchOptions = {}) {
    return (await this.searchPage(query, cursor, options)).results;
  }
  getProduct(sku: string) { return this.call<Product>("get_product", {sku}); }
  getOrder(order_id: string) { return this.call<Order>("get_order", {order_id}); }
  async listCategories() {
    return (await this.call<{categories: Record<string, number>}>("list_categories")).categories;
  }
  getPolicy() { return this.call<Policy>("get_policy"); }
  propose(mission_id: string, sku: string, qty: number): Promise<Proposal>;
  propose(mission_id: string, items: BasketItem[]): Promise<Proposal>;
  propose(mission_id: string, skuOrItems: string | BasketItem[], qty?: number) {
    const items = typeof skuOrItems === "string" ? [{sku: skuOrItems, qty}] : skuOrItems;
    return this.call<Proposal>("propose_purchase", {mission_id, items});
  }
  place(approval_id: string) {
    return this.call<Order | {status:"REFUSED"; reason:string}>("place_order",{approval_id});
  }
  /** Approvals not used or expired yet, for when the reply to propose was lost. */
  async approvals(missionId: string) {
    return (await this.call<{approvals:Approval[]}>("list_approvals", {mission_id:missionId})).approvals;
  }
  async orders(missionId?: string) {
    return (await this.call<{orders:Order[]}>("list_orders", {mission_id:missionId})).orders;
  }
  audit() { return this.call<{ok:boolean;entries:number}>("verify_audit_log"); }
}
