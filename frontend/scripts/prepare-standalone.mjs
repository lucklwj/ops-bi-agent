import { cpSync, existsSync } from "node:fs";
import { join } from "node:path";

const root = process.cwd();
const standalone = join(root, ".next", "standalone");
if (!existsSync(join(standalone, "server.js"))) {
  console.error("standalone server missing: run `npm run build` first");
  process.exit(1);
}

const staticSource = join(root, ".next", "static");
if (existsSync(staticSource)) {
  cpSync(staticSource, join(standalone, ".next", "static"), { recursive: true });
}

const publicSource = join(root, "public");
if (existsSync(publicSource)) {
  cpSync(publicSource, join(standalone, "public"), { recursive: true });
}

const runScript = join(root, "run.sh");
if (existsSync(runScript)) {
  cpSync(runScript, join(standalone, "run.sh"));
}

console.log("standalone assets ready");
