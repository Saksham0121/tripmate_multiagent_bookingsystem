import { betterAuth, type BetterAuthOptions } from "better-auth";
import { nextCookies } from "better-auth/next-js";
import { Pool } from "pg";

// Users live in TripMate's Postgres. BETTER_AUTH_SECRET and BETTER_AUTH_URL come from the environment.
export const authOptions = {
  database: new Pool({ connectionString: process.env.DATABASE_URL }),
  emailAndPassword: { enabled: true, minPasswordLength: 8 },
  plugins: [nextCookies()], // must stay last: lets server actions set the session cookie
} satisfies BetterAuthOptions;

export const auth = betterAuth(authOptions);
export type Session = NonNullable<Awaited<ReturnType<typeof auth.api.getSession>>>;
