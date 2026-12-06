import type { LoginConfig } from "./types";
export function loginConfig(): LoginConfig {
  return {
    demo: process.env.AGENTOS_DEMO === "1",
    issuer: process.env.OIDC_ISSUER || "",
    clientId: process.env.OIDC_CLIENT_ID || "",
    audience: process.env.OIDC_AUDIENCE || "",
    scope: process.env.OIDC_SCOPE || "openid profile",
  };
}
