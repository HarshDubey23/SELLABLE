/**
 * Offline verification for the AI SDK TypeScript MCP example.
 * Signs an isolated temporary mission, lists converted AI SDK tools, and
 * drives refusal + approval + replay protection without any LLM API key.
 */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  REPO_ROOT,
  createSellableMcpClient,
  findAmountOrPayeeFields,
  resolvePythonCommand,
} from "./ai-sdk-agent.js";

type McpResult = {
  isError?: boolean;
  structuredContent?: unknown;
  content?: Array<{ type: string; text?: string }>;
};

function parseStructured<T>(result: McpResult): T {
  assert.ok(!result.isError, `Unexpected MCP tool error: ${JSON.stringify(result)}`);
  if (result.structuredContent !== undefined) {
    return result.structuredContent as T;
  }
  const text = result.content?.find((b) => b.type === "text")?.text;
  if (!text) {
    throw new Error("MCP tool returned neither structuredContent nor text content");
  }
  return JSON.parse(text) as T;
}

async function runTool<T>(
  tool: { execute?: (input: any, options: any) => any } | undefined,
  args: Record<string, unknown>,
  id: string,
): Promise<T> {
  assert.ok(tool && typeof tool.execute === "function", "Missing AI SDK tool execute()");
  const raw = await tool.execute(args, {
    toolCallId: id,
    messages: [],
    context: {},
  });
  if (raw && typeof raw === "object" && Symbol.asyncIterator in raw) {
    throw new Error("Unexpected streaming response from synchronous MCP tool");
  }
  return parseStructured<T>(raw as McpResult);
}

async function main(): Promise<void> {
  const python = resolvePythonCommand();
  const tempHome = fs.mkdtempSync(
    path.join(os.tmpdir(), "sellable-ai-sdk-check-"),
  );
  const env = {
    ...process.env,
    SELLABLE_HOME: tempHome,
    PYTHONPATH: process.env.PYTHONPATH
      ? `${REPO_ROOT}${path.delimiter}${process.env.PYTHONPATH}`
      : REPO_ROOT,
  };

  try {
    execFileSync(
      python,
      [
        "-m",
        "mcp_server.server",
        "mission",
        "new",
        "--budget",
        "2000",
        "--category",
        "books",
        "--forbid",
        "electronics",
        "--hours",
        "1",
      ],
      { cwd: REPO_ROOT, env, stdio: "pipe" },
    );

    const client = await createSellableMcpClient({
      sellableHome: tempHome,
      pythonCommand: python,
    });
    try {
      const { tools: definitions } = await client.listTools();
      const names = new Set(definitions.map((t) => t.name));
      for (const expected of [
        "list_missions",
        "search_catalog",
        "propose_purchase",
        "place_order",
        "verify_audit_log",
      ]) {
        assert.ok(names.has(expected), `Missing expected MCP tool: ${expected}`);
      }
      assert.deepEqual(
        findAmountOrPayeeFields(definitions),
        [],
        "MCP tool schema must not expose amount or payee inputs",
      );

      const aiTools = await client.tools();
      for (const expected of names) {
        assert.ok(
          expected in aiTools && typeof aiTools[expected]?.execute === "function",
          `AI SDK tool conversion missing execute(): ${expected}`,
        );
      }

      const missions = await runTool<{
        missions: Array<{ mission_id: string }>;
      }>(aiTools.list_missions, {}, "c1");
      assert.equal(missions.missions.length, 1);
      const missionId = missions.missions[0].mission_id;

      const catalog = await runTool<{
        results: Array<{ sku: string; price_paise: number }>;
      }>(aiTools.search_catalog, { category: "books", max_results: 10 }, "c2");
      assert.ok(catalog.results.length > 0, "Expected at least one book SKU");
      const cheapest = [...catalog.results].sort(
        (a, b) => a.price_paise - b.price_paise,
      )[0];

      // 1. Overspend refusal via converted AI SDK tool
      const overBudget = await runTool<{ decision: string; rule_id?: string }>(
        aiTools.propose_purchase,
        { mission_id: missionId, items: [{ sku: cheapest.sku, qty: 20 }] },
        "c3",
      );
      assert.equal(overBudget.decision, "REJECT");
      assert.equal(overBudget.rule_id, "R1_BUDGET");

      // 2. Approved proposal + single simulated order + replay refusal
      const approved = await runTool<{
        decision: string;
        approval_id?: string;
      }>(
        aiTools.propose_purchase,
        { mission_id: missionId, items: [{ sku: cheapest.sku, qty: 1 }] },
        "c4",
      );
      assert.equal(approved.decision, "APPROVE");
      assert.ok(approved.approval_id, "Expected approval_id on APPROVE");

      const paid = await runTool<{ status: string; order_id?: string }>(
        aiTools.place_order,
        { approval_id: approved.approval_id },
        "c5",
      );
      assert.equal(paid.status, "PAID");

      const replay = await runTool<{ status: string }>(
        aiTools.place_order,
        { approval_id: approved.approval_id },
        "c6",
      );
      assert.equal(replay.status, "REFUSED");

      const audit = await runTool<{ ok: boolean; entries: number }>(
        aiTools.verify_audit_log,
        {},
        "c7",
      );
      assert.equal(audit.ok, true);
      assert.ok(audit.entries >= 3);

      console.log(
        `PASS AI SDK MCP check (${definitions.length} tools, order=${paid.order_id}, audit_entries=${audit.entries})`,
      );
    } finally {
      await client.close();
    }
  } finally {
    fs.rmSync(tempHome, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
