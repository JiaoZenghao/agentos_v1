"use client";
import { UserManager, WebStorageStateStore } from "oidc-client-ts";
import type { LoginConfig } from "./types";

export function identityProvider(config: LoginConfig) {
  return new UserManager({
    authority: config.issuer,
    client_id: config.clientId,
    redirect_uri: location.origin + "/auth/callback",
    response_type: "code",
    scope: config.scope,
    automaticSilentRenew: false,
    loadUserInfo: false,
    extraQueryParams: config.audience ? { audience: config.audience } : {},
    userStore: new WebStorageStateStore({ store: sessionStorage }),
  });
}
