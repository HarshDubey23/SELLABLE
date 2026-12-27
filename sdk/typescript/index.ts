/** Sessionless merchant client for Node.js 22+. Keep tokens on the server. */
export type Mission = {mission_id: string; remaining_paise: number; status: string};
export type Product = {sku: string; name: string; category: string; price_paise: number; stock_left: number};
export type Proposal = {decision: "PENDING"; approval_id: string; expires_in_seconds: number}
  | {decision: "REJECT"; reason: string; rule_id: string};
export type Order = {status: "PAID"; provider: "simulated"; order_id: string; amount_paise: number};
export class Sellable {
  #token: string;
  #url: string;
  #id = 0;
  private constructor(token: string, url: string) {
    const u = new URL(url);
    if (!token || u.protocol !== "http:" || u.hostname !== "127.0.0.1" || u.pathname !== "/mcp" || u.username)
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
    const response = await fetch(this.#url, {method:"POST", redirect:"error",
      signal:AbortSignal.timeout(15000), headers:{Authorization:"Bearer "+this.#token,
        "Content-Type":"application/json", Accept:"application/json, text/event-stream"},
      body:JSON.stringify({jsonrpc:"2.0", id, method, params})});
    if (!response.ok) throw new Error("HTTP "+response.status);
    if (notify) return;
    const msg = await response.json();
    const fallback = "Merchant request failed";
    if (msg?.id !== id) throw new Error(fallback);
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
    return (await this.send("tools/call", {name, arguments:args})).structuredContent;
  }
  async missions() { return (await this.call<{missions:Mission[]}>("list_missions")).missions; }
  searchPage(query = "", cursor?: string) {
    return this.call<{count:number; results:Product[]; next_cursor?:string}>("search_catalog",{query,cursor});
  }
  async search(query = "", cursor?: string) { return (await this.searchPage(query, cursor)).results; }
  propose(mission_id: string, sku: string, qty: number) {
    return this.call<Proposal>("propose_purchase",{mission_id,items:[{sku,qty}]});
  }
  place(approval_id: string) {
    return this.call<Order | {status:"REFUSED"; reason:string}>("place_order",{approval_id});
  }
  async orders() { return (await this.call<{orders:Order[]}>("list_orders")).orders; }
  audit() { return this.call<{ok:boolean;entries:number}>("verify_audit_log"); }
}
