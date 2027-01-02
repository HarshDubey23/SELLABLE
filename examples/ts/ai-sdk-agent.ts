/**
 * Use SELLABLE from a TypeScript agent via the Vercel AI SDK MCP client.
 *
 * Connects to `mcp_server.server` over stdio, exposes its tools to any
 * OpenAI-compatible provider, and leaves pricing and R1-R12 policy enforcement
 * to the server. No tool lets the model specify an amount or payee.
 */
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createMCPClient } from "@ai-sdk/mcp";
import { StdioMCPTransport } from "@ai-sdk/mcp/mcp-stdio";
import { createOpenAI } from "@ai-sdk/openai";
import { generateText, stepCountIs, type LanguageModel } from "ai";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function findRepoRoot(startDir: string): string {
  let dir = startDir;
  while (true) {
    if (existsSync(path.join(dir, "mcp_server", "server.py"))) {
      return dir;
    }
    const parent = path.dirname(dir);
    if (parent === dir) {
      return path.resolve(startDir, "..", "..");
    }
    dir = parent;
  }
}

export const REPO_ROOT = findRepoRoot(__dirname);

const FORBIDDEN_MODEL_FIELDS = new Set([
  "amount",
  "amount_inr",
  "payee",
  "price",
]);

export type SellableClientOptions = {
  sellableHome?: string;
  pythonCommand?: string;
};

export function resolvePythonCommand(preferred?: string): string {
  if (preferred) return preferred;
  if (process.env.PYTHON) return process.env.PYTHON;
  const venvWin = path.join(REPO_ROOT, ".venv", "Scripts", "python.exe");
  if (existsSync(venvWin)) return venvWin;
  const venvPosix = path.join(REPO_ROOT, ".venv", "bin", "python");
  if (existsSync(venvPosix)) return venvPosix;
  for (const candidate of ["python", "python3"]) {
    try {
      execFileSync(candidate, ["--version"], { stdio: "ignore" });
      return candidate;
    } catch {
      continue;
    }
  }
  return "python";
}

function serverEnv(sellableHome?: string): Record<string, string> {
  const env: Record<string, string> = {};
  for (const [key, val] of Object.entries(process.env)) {
    // Keep OS/Python environment intact, without forwarding LLM API keys.
    if (
      typeof val === "string" &&
      !key.endsWith("_API_KEY") &&
      key !== "GITHUB_MODELS_TOKEN"
    ) {
      env[key] = val;
    }
  }
  if (sellableHome) {
    env.SELLABLE_HOME = sellableHome;
  }
  env.PYTHONPATH = env.PYTHONPATH
    ? `${REPO_ROOT}${path.delimiter}${env.PYTHONPATH}`
    : REPO_ROOT;
  return env;
}

export async function createSellableMcpClient(
  options: SellableClientOptions = {},
) {
  const transport = new StdioMCPTransport({
    command: resolvePythonCommand(options.pythonCommand),
    args: ["-m", "mcp_server.server"],
    cwd: REPO_ROOT,
    env: serverEnv(options.sellableHome),
  });
  return createMCPClient({ transport });
}

export function findAmountOrPayeeFields(
  definitions: Array<{
    name: string;
    inputSchema?: { properties?: Record<string, unknown> };
  }>,
): string[] {
  const violations: string[] = [];
  for (const tool of definitions) {
    const props = Object.keys(tool.inputSchema?.properties ?? {});
    const bad = props.filter((prop) => FORBIDDEN_MODEL_FIELDS.has(prop));
    if (bad.length > 0) {
      violations.push(`${tool.name}: ${bad.join(", ")}`);
    }
  }
  return violations;
}

export async function runShoppingAgent(options: {
  prompt: string;
  model: LanguageModel;
  sellableHome?: string;
}): Promise<string> {
  const client = await createSellableMcpClient({
    sellableHome: options.sellableHome,
  });
  try {
    const { tools: definitions } = await client.listTools();
    const violations = findAmountOrPayeeFields(definitions);
    if (violations.length > 0) {
      throw new Error(
        `Refusing unsafe MCP tool schemas: ${violations.join("; ")}`,
      );
    }

    const tools = await client.tools();
    const result = await generateText({
      model: options.model,
      system:
        client.instructions ||
        "Inspect active missions and shop using SKU and quantity only.",
      prompt: options.prompt,
      tools,
      stopWhen: stepCountIs(10),
    });
    return result.text;
  } finally {
    await client.close();
  }
}

async function main(): Promise<void> {
  const apiKey = process.env.OPENAI_API_KEY;
  if (!apiKey) {
    console.error(
      [
        "Missing OPENAI_API_KEY.",
        "Usage:",
        "  sellable-mcp mission new --budget 2000 --category books --forbid electronics",
        "  export OPENAI_API_KEY=...            # or set OPENAI_BASE_URL for Groq/OpenRouter/Ollama",
        "  export MODEL=gpt-4o-mini             # optional",
        '  npm start -- "Buy one affordable book"',
        "",
        "For offline verification without an API key, run: npm run check",
      ].join("\n"),
    );
    process.exitCode = 1;
    return;
  }

  const provider = createOpenAI({
    apiKey,
    baseURL: process.env.OPENAI_BASE_URL,
  });
  const modelId = process.env.MODEL || "gpt-4o-mini";
  const prompt = process.argv.slice(2).join(" ") || "Buy one affordable book.";

  const reply = await runShoppingAgent({
    prompt,
    model: provider.chat(modelId),
  });
  console.log(reply);
}

const isEntrypoint =
  process.argv[1] !== undefined &&
  import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;

if (isEntrypoint) {
  main().catch((err) => {
    console.error(err);
    process.exitCode = 1;
  });
}
