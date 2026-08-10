import { existsSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const projectRoot = resolve(frontendRoot, "..");
const configuredPython = process.env.PYTHON;
const candidates = [
  configuredPython,
  join(projectRoot, ".venv", "bin", "python"),
  join(projectRoot, ".venv", "Scripts", "python.exe"),
  process.platform === "win32" ? "python" : "python3",
].filter((candidate) => candidate !== undefined);
const python = candidates.find(
  (candidate) => candidate === "python" || candidate === "python3" || existsSync(candidate),
);

if (python === undefined) {
  throw new Error("Python was not found; create .venv or set PYTHON");
}

const result = spawnSync(
  python,
  [join(projectRoot, "scripts", "export_openapi.py"), ...process.argv.slice(2)],
  { cwd: projectRoot, stdio: "inherit" },
);

if (result.error !== undefined) {
  throw result.error;
}
process.exit(result.status ?? 1);
