// Check this repo's dsh example against the real `@deepseek-ai/dsh-mcp-client` Config.
//
// Why: dsh does not report a config that failed validation in the chat panel — the
// plugin instance simply never assembles, so you see no tools and no connection
// error. That is indistinguishable from "not configured" without a direct check.
//
//   node examples/dsh/check-config.mjs
//   node examples/dsh/check-config.mjs "<path to @deepseek-ai/dsh>/node_modules"
//
// The second argument is the directory that contains `@deepseek-ai/dsh-mcp-client`;
// by default this script looks for the npm-installed dsh (0.1.0-rc.7+).
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const example = join(here, "cordis.patch.yml");

const modulesDir =
  process.argv[2] ??
  join(process.env.APPDATA ?? "", "npm", "node_modules", "@deepseek-ai", "dsh", "node_modules");
const pluginEntry = join(modulesDir, "@deepseek-ai", "dsh-mcp-client", "lib", "index.js");

const require = createRequire(join(modulesDir, "noop.js"));
const yaml = require("js-yaml");
const { Config } = await import(pathToFileURL(pluginEntry).href);

// dsh evaluates `!!js` in the host process; for schema validation any string works.
const JsType = new yaml.Type("tag:yaml.org,2002:js", {
  kind: "scalar",
  construct: (data) => String(data),
});

function loadEntries(text) {
  const doc = yaml.load(text, { schema: yaml.DEFAULT_SCHEMA.extend([JsType]) });
  const entries = [];
  for (const item of doc ?? []) {
    for (const entry of item?.insert ?? []) entries.push(entry);
  }
  return entries;
}

let failed = 0;

function report(label, config) {
  try {
    Config(config); // schemastery schemas are callable: they coerce or throw.
    console.log(`OK   ${label}`);
  } catch (error) {
    failed += 1;
    console.log(`FAIL ${label}\n     ${String(error.message).replace(/\s+/g, " ")}`);
  }
}

console.log(`checking ${example} against ${pluginEntry}\n`);

const entries = loadEntries(readFileSync(example, "utf8"));
if (entries.length === 0) {
  console.log("FAIL no `insert` entry found in the example");
  process.exit(1);
}
for (const entry of entries) report(`entry ${entry.id ?? "(no id)"}`, entry.config);

// Two shapes people get wrong: a boolean `reconnect`, and a missing `reconnect`
// (which is valid — the defaults already enable it).
const base = {
  serverName: "ark-core",
  transport: "streamable-http",
  url: "http://127.0.0.1:8650/mcp",
  headers: { Authorization: "Bearer x" },
};
console.log("");
report("reconnect omitted (valid, defaults to enabled)", base);

try {
  Config({ ...base, reconnect: true });
  console.log("??   reconnect: true was accepted — the schema changed, update this script");
} catch {
  console.log("NOTE reconnect: true is rejected by the schema (expected)");
}

process.exit(failed === 0 ? 0 : 1);
