// Local backup/restore of the Supabase data. Output holds real names: it goes
// to private/ (git-ignored) and must never leave this machine.
//
//   node scripts/db-backup.mjs export
//   node scripts/db-backup.mjs restore private/backup-YYYY-MM-DD
//
// Uses NEXT_PUBLIC_SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY from .env.local.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";

process.loadEnvFile(new URL("../.env.local", import.meta.url));
const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const key = process.env.SUPABASE_SERVICE_ROLE_KEY;
if (!url || !key) throw new Error("Missing Supabase URL or service role key in .env.local");

// Foreign-key order: restore inserts in this order.
const TABLES = ["profiles", "shifts", "shift_audit", "time_off", "user_activity"];
const PAGE = 500;

async function api(path, init = {}) {
  const res = await fetch(`${url}${path}`, {
    ...init,
    headers: { apikey: key, Authorization: `Bearer ${key}`, "Content-Type": "application/json", ...init.headers },
  });
  if (!res.ok) throw new Error(`${path}: ${res.status} ${await res.text()}`);
  return res;
}

async function count(table) {
  const res = await api(`/rest/v1/${table}?select=id&limit=1`, { headers: { Prefer: "count=exact" } });
  return Number(res.headers.get("content-range").split("/")[1]);
}

async function readAll(table) {
  const rows = [];
  for (let offset = 0; ; offset += PAGE) {
    const page = await (await api(`/rest/v1/${table}?select=*&order=id&limit=${PAGE}&offset=${offset}`)).json();
    rows.push(...page);
    if (page.length < PAGE) return rows;
  }
}

const [command, dir] = process.argv.slice(2);

if (command === "export") {
  const out = `private/backup-${new Date().toISOString().slice(0, 10)}`;
  mkdirSync(out, { recursive: true });
  const save = (name, data) => writeFileSync(`${out}/${name}.json`, JSON.stringify(data, null, 1));
  for (const table of TABLES) {
    const rows = await readAll(table);
    const expected = await count(table);
    if (rows.length !== expected) throw new Error(`${table}: read ${rows.length} of ${expected} rows`);
    save(table, rows);
    console.log(table, rows.length);
  }
  save("auth_users", await (await api("/auth/v1/admin/users?per_page=1000")).json());
  save("api_schema", await (await api("/rest/v1/")).json());
  console.log("saved to", out);
} else if (command === "restore" && dir) {
  // Only into an empty database (migrations applied, no seed).
  for (const table of TABLES) {
    if (await count(table)) throw new Error(`${table} is not empty, refusing to restore`);
  }
  for (const table of TABLES) {
    const rows = JSON.parse(readFileSync(`${dir}/${table}.json`, "utf8"));
    for (let i = 0; i < rows.length; i += PAGE) {
      await api(`/rest/v1/${table}`, { method: "POST", body: JSON.stringify(rows.slice(i, i + PAGE)) });
    }
    console.log(table, await count(table), "of", rows.length);
  }
} else {
  console.log("usage: db-backup.mjs export | restore <backup-dir>");
}
