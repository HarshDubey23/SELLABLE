import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const sdkDir = dirname(fileURLToPath(import.meta.url));
const tscBin = resolve(sdkDir, "node_modules/typescript/bin/tsc");

if (!existsSync(join(sdkDir, "dist/index.js")) || !existsSync(join(sdkDir, "dist/index.d.ts"))) {
  throw new Error("dist/ is missing; run `npm run build` before `npm run pack:check`.");
}

function runNpm(args, cwd) {
  const npmExec = process.env.npm_execpath;
  if (npmExec && existsSync(npmExec)) {
    return execFileSync(process.execPath, [npmExec, ...args], {
      cwd,
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
  }
  return execFileSync("npm", args, {
    cwd,
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
    shell: process.platform === "win32",
  });
}

const workDir = mkdtempSync(join(tmpdir(), "sellable-ts-pack-"));
try {
  const packJson = runNpm(["pack", "--ignore-scripts", "--json", "--pack-destination", workDir], sdkDir);
  const packed = JSON.parse(packJson);
  assert.equal(packed.length, 1, "expected exactly one packed tarball");
  const [{ filename, files }] = packed;

  const actualFiles = files.map((f) => f.path).sort();
  const expectedFiles = ["README.md", "dist/index.d.ts", "dist/index.js", "package.json"];
  assert.deepEqual(actualFiles, expectedFiles, `unexpected tarball contents: ${actualFiles.join(", ")}`);

  const consumerDir = join(workDir, "consumer");
  const pkgPath = join(workDir, filename);
  mkdirSync(consumerDir);
  writeFileSync(
    join(consumerDir, "package.json"),
    JSON.stringify({ name: "consumer-smoke", private: true, type: "module" }, null, 2),
    "utf8",
  );

  runNpm(["install", "--offline", "--ignore-scripts", "--no-audit", "--no-fund", pkgPath], consumerDir);

  const installedPkg = JSON.parse(
    readFileSync(join(consumerDir, "node_modules/@sellable/merchant-client/package.json"), "utf8"),
  );
  assert.equal(installedPkg.name, "@sellable/merchant-client");
  assert.equal(installedPkg.private, true, "publishing must stay disabled until scope/release setup is approved");

  // Runtime ESM import check (and loopback URL refusal without hitting the network).
  execFileSync(
    process.execPath,
    [
      "--input-type=module",
      "-e",
      [
        'import assert from "node:assert/strict";',
        'import { Sellable } from "@sellable/merchant-client";',
        'assert.equal(typeof Sellable.connect, "function");',
        'await assert.rejects(() => Sellable.connect("tok", "https://example.com/mcp"), /loopback/);',
      ].join("\n"),
    ],
    { cwd: consumerDir, stdio: "inherit" },
  );

  // TypeScript declaration check in the clean consumer project.
  writeFileSync(
    join(consumerDir, "tsconfig.json"),
    JSON.stringify(
      {
        compilerOptions: {
          strict: true,
          target: "ES2022",
          module: "NodeNext",
          moduleResolution: "NodeNext",
          noEmit: true,
        },
        files: ["smoke.ts"],
      },
      null,
      2,
    ),
    "utf8",
  );
  writeFileSync(
    join(consumerDir, "smoke.ts"),
    [
      'import { Sellable } from "@sellable/merchant-client";',
      'import type { Approval, BasketItem, Mission, Order, Policy, Product, Proposal, SearchOptions } from "@sellable/merchant-client";',
      "",
      "export async function smoke(token: string, opts: SearchOptions, basket: BasketItem[]) {",
      "  const client: Sellable = await Sellable.connect(token);",
      "  const missions: Mission[] = await client.missions();",
      "  const products: Product[] = await client.search(\"book\", undefined, opts);",
      "  const product: Product = await client.getProduct(products[0].sku);",
      "  const price: string = products[0].price;",
      "  const currency: string | undefined = products[0].currency;",
      "  const rating: number | null = product.rating;",
      "  const description: string | undefined = product.description;",
      "  const mission = missions[0];",
      "  const budget: string = mission.budget;",
      "  const spent: string = mission.spent;",
      "  const pending: string = mission.pending;",
      "  const remaining: string = mission.remaining;",
      "  const missionCurrency: string | undefined = mission.currency;",
      "  const maxItemPrice: string | undefined = mission.max_item_price;",
      "  const confirmOver: string | undefined = mission.confirm_over;",
      "  const legacyProduct: Product = { sku: \"LEGACY\", name: \"Legacy\", category: \"books\", price_paise: 100, price: \"₹1.00\", rating: null, stock_left: 1 };",
      "  const usdProduct: Product = { ...legacyProduct, currency: \"USD\" };",
      "  const legacyMission: Mission = { mission_id: \"m\", intent: \"books\", status: \"active\", budget: \"₹1.00\", spent: \"₹0.00\", pending: \"₹0.00\", remaining: \"₹1.00\", remaining_paise: 100, allowed_categories: [\"books\"], forbidden_categories: [], expires_in_minutes: 60 };",
      "  const usdMission: Mission = { ...legacyMission, currency: \"USD\" };",
      "  const policy: Policy = await client.getPolicy();",
      "  const proposal: Proposal = await client.propose(missions[0].mission_id, basket);",
      "  const approvals: Approval[] = await client.approvals(missions[0].mission_id);",
      "  if (approvals.length) await client.place(approvals[0].approval_id);",
      "  if (proposal.decision === \"PENDING\") {",
      "    const placed: Order | { status: \"REFUSED\"; reason: string } = await client.place(proposal.approval_id);",
      "    return { products, product, policy, placed, price, currency, rating, description, budget, spent, pending, remaining, missionCurrency, maxItemPrice, confirmOver, legacyProduct, usdProduct, legacyMission, usdMission };",
      "  }",
      "  return { products, product, policy, proposal, price, currency, rating, description, budget, spent, pending, remaining, missionCurrency, maxItemPrice, confirmOver, legacyProduct, usdProduct, legacyMission, usdMission };",
      "}",
    ].join("\n"),
    "utf8",
  );
  execFileSync(process.execPath, [tscBin, "-p", join(consumerDir, "tsconfig.json")], {
    cwd: consumerDir,
    stdio: "inherit",
  });

  console.log(`pack:check passed (${filename}: ${actualFiles.join(", ")})`);
} finally {
  rmSync(workDir, { recursive: true, force: true });
}
