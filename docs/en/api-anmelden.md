# Signing in to the API

The native app calls the JSON API at `/api/v1` with an OIDC access token (`Authorization: Bearer …`). It is its own public OIDC client (authorization code with PKCE). A cookie never opens the API.

The apps' redirect URI is the same for all installations: **`tutti://oauth`** (a custom URL scheme for native apps per RFC 8252). Enter exactly this value for the app client at the provider; `GET /api/v1/server` reports it as `app_redirect_uri`. The apps support PocketID, Authentik, and Entra. Authelia only allows redirect URIs with `http` or `https` and therefore only works for web access (see below).

1. **PocketID:** Create a second OIDC client for the app (public, PKCE, callback URL `tutti://oauth`) and allow the `tutti-…` groups for it. For Authentik and Entra see below.
2. Enter in `OIDC_API_AUDIENCE` the value that the access token carries in `aud` (for PocketID usually the client ID of the app). Without a value the API is off.
3. Tutti checks the signature (`jwks_uri` of the discovery), `iss`, `aud`, `exp`, and `sub`. Groups come from the `groups` claim and go through the same code as for web login. If the claim is missing from the token (always the case with PocketID), Tutti queries the userinfo endpoint (cached for one minute per token). If `OIDC_REQUIRED_GROUPS` is set, the API rejects tokens without one of these groups with `401`.

**Entra:**

1. In the same app registration, under *Expose an API*, set the application ID URI (`api://<client-id>`) and create a scope `access_as_user`.
2. In the *Manifest*, set `requestedAccessTokenVersion` to `2`. Tutti rejects a version 1 token (`iss` `https://sts.windows.net/…`) and writes a hint to the log.
3. The app roles of the same registration (see [Microsoft Entra ID](anmeldung.md#microsoft-entra-id)) arrive as the `roles` claim in the access token. For Entra, Tutti never queries the userinfo endpoint; it belongs to Microsoft Graph and does not accept tokens of other APIs. `roles` and, if desired, `email` (optional claim for the access token) must therefore be in the token itself.
4. Create a separate registration for the app as a public client (platform *Mobile and desktop applications*, custom redirect URI `tutti://oauth`), give it the scope `access_as_user` under *API permissions*, and grant consent.
5. `OIDC_API_AUDIENCE` is the `aud` of the token. For version 2 tokens this is the client ID (GUID) of the registration that exposes the API, not the application ID URI. When in doubt, decode the payload of a token locally, not on a third-party web page. `OIDC_API_CLIENT_ID` is the client ID of the app registration. `OIDC_API_SCOPES` must contain a scope of your own API, otherwise startup aborts.

```
OIDC_API_AUDIENCE=<client-id>
OIDC_API_CLIENT_ID=<client-id-of-the-app>
OIDC_API_SCOPES=openid profile email api://<client-id>/access_as_user
```

**Authentik:**

1. Create the native app as its own provider and its own application: client type *public*, PKCE, redirect URI `tutti://oauth` (mode *strict*), same signing key as the web provider.
2. The issuer of this provider `https://<host>/application/o/<slug-of-the-app>/` goes into `OIDC_API_ISSUER`. `OIDC_API_AUDIENCE` and `OIDC_API_CLIENT_ID` are the client ID of this provider.
3. Both providers must use the same subject mode so that web login and app return the same `sub` and one person does not become two users. Only *Based on the User's hashed ID* (default) and *Based on the User's UUID* are allowed. The modes with username or email address make `sub` mutable, which would mean users are identified by their email address.
4. Tutti adds groups and email via the userinfo endpoint if they are missing from the access token.

```
OIDC_API_ISSUER=https://auth.example.org/application/o/tutti-app/
OIDC_API_AUDIENCE=<client-id-of-the-app>
OIDC_API_CLIENT_ID=<client-id-of-the-app>
```

**Authelia:** Not supported for the apps. According to the Authelia documentation (client setting `redirect_uris`), the scheme of a redirect URI must be `http` or `https`, so `tutti://oauth` cannot be entered there. Web access with Authelia is unaffected. If `OIDC_PROVIDER=authelia` and `OIDC_API_AUDIENCE` is set, Tutti writes a warning to the log at startup.

The app has no fixed server: After you enter the address, it reads `GET /api/v1/server` without signing in (name, issuer (`OIDC_API_ISSUER`, if empty `OIDC_ISSUER`), discovery, `OIDC_API_CLIENT_ID`, `OIDC_API_AUDIENCE`, `OIDC_API_SCOPES`, operating mode, features, redirect URI) and signs in with that. If the app's client ID differs from the audience, set `OIDC_API_CLIENT_ID`. For a QR code the address of the installation is enough: The profile page shows it under “Set up the app” (`<BASE_URL>/app`, see [Features](funktionen.md)). `GET /api/v1/ping` checks a token. Endpoints, models, errors, and flows for the app are described in [docs/api/](api/README.md), the OpenAPI schema in `docs/api/openapi-v1.json`. Within `/api/v1` only extensions are added; whatever breaks existing clients gets `/api/v2`.
