// Creates/updates Better Auth's tables (user, session, account, verification).
// Run: npm run auth:migrate
import { getMigrations } from "better-auth/db/migration";
import { authOptions } from "../lib/auth.ts";

const { toBeCreated, toBeAdded, runMigrations } = await getMigrations(authOptions);
console.log("create:", toBeCreated.map((t) => t.table), "add columns to:", toBeAdded.map((t) => t.table));
await runMigrations();
await authOptions.database.end();
console.log("Better Auth tables are up to date");
