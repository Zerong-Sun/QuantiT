// Run against the built workbench and its local research publications.
import { spawnSync } from "node:child_process";
import { readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

const directory = fileURLToPath(new URL(".", import.meta.url));
const suites = readdirSync(directory).filter(file => file.endsWith(".mjs") && file !== "acceptance.mjs");
const failures = [];
for (const file of suites) {
  console.log(`\nRunning ${file}`);
  const result = spawnSync(process.execPath, [file], { cwd: directory, stdio: "inherit" });
  if (result.status !== 0) failures.push(file);
}
console.log(`\nPassed ${suites.length - failures.length}/${suites.length} UI suites`);
if (failures.length) {
  console.error("Failed", failures.join(", "));
  process.exitCode = 1;
}
