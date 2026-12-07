# Setting up sign-in

An instance belongs to one club and signs in at exactly one provider. The provider is set in `OIDC_PROVIDER`, setup happens only through environment variables, nothing needs to be changed in the app. Who may sign in is decided first by the provider (assignment or allowed groups on the client). In addition, `OIDC_REQUIRED_GROUPS` lets in only members of certain groups or roles. All providers use authorization code with PKCE, Tutti stores no passwords. The provider only determines who may sign in and who is app admin: a group, for example `tutti-admins`, whose name is set in `OIDC_ADMIN_GROUPS` (with Entra an app role with this value). Members and roles are assigned by the app, see [Roles and permissions](rollen-und-rechte.md). The redirect URI is always `<BASE_URL>/auth/callback`, the sign-out URL `<BASE_URL>/auth/logged-out`. The client secret goes in `.env.local`, never in the `.env`.

## PocketID

1. Under *Administration → OIDC Clients*, create a client `Tutti` with *Add OIDC Client*.
2. Enter `<BASE_URL>/auth/callback` as the callback URL, for example `https://noten.example.org/auth/callback`. Enter `<BASE_URL>/auth/logged-out` as the logout callback URL, otherwise PocketID rejects the redirect after signing out.
3. On the *General* tab, enable the *PKCE* option and save.
4. Enter the client ID and secret as `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET`. `OIDC_ISSUER` is the address of the PocketID instance, for example `https://id.example.org`.
5. Under *Administration → User Groups*, create the admin group, for example `tutti-admins`, add the app admins to it, and enter its technical name (not the display name) in `OIDC_ADMIN_GROUPS`. Tutti needs no other groups.
6. Recommended: On the client under *Allowed User Groups*, select the groups that may sign in. The board or an app admin admits members in the app. Who may sign in is decided by the provider alone, so the client may only allow groups that should end up in Tutti.

The admin role depends only on the `groups` claim of the signed token, never on the email address. The application requests the scope `groups` itself. If the claim is missing, that counts as "in no group": Whoever was app admin no longer is after the next login.

Signing out also ends the session at PocketID (RP-initiated logout through the `end_session_endpoint` from discovery), after which PocketID leads back to "You are signed out". If the IdP offers no such endpoint, only the session in Tutti ends, the next sign-in asks again with `prompt=login` anyway.

`.env` for PocketID (the secret in `.env.local`):

```
OIDC_PROVIDER=pocketid
OIDC_ISSUER=https://id.example.org
OIDC_CLIENT_ID=<client-id>
OIDC_ADMIN_GROUPS=tutti-admins
```

## Microsoft Entra ID

1. In the Entra admin center, under *App registrations → New registration*, create `Tutti`, account type *Accounts in this organizational directory only*. Platform *Web* with the redirect URI `<BASE_URL>/auth/callback`, for example `https://noten.example.org/auth/callback`. Under *Authentication*, add `<BASE_URL>/auth/logged-out` as a second redirect URI of the platform *Web*. Entra checks the redirect after signing out against the redirect URIs. Leave the front-channel logout URL empty.
2. Under *Certificates & secrets*, create a client secret with an expiry date and enter the **value** (not the ID) as `OIDC_CLIENT_SECRET`.
3. Under *App roles*, create the role `tutti-admins` for users and groups. Tutti needs no other roles. What matters is the role's *value*. Tutti reads it from the `roles` claim, because Entra's `groups` claim contains only object IDs.
4. Under *Enterprise applications → Tutti → Properties*, set *Assignment required* to *Yes* and under *Users and groups* assign people or groups, app admins with the role `tutti-admins`, everyone else without a role. Whoever has no assignment cannot sign in. Assigning whole groups instead of individual people requires Entra ID P1 or higher.
5. Optional, for the email address: Under *Token configuration*, add the optional claim `email` for the ID token. If it is missing, Tutti asks the userinfo endpoint, and sign-in continues even without an email address.
6. `OIDC_ISSUER` is the v2.0 issuer of exactly one tenant, with the tenant ID (GUID) and without a trailing slash. Otherwise startup aborts. `OIDC_ADMIN_GROUPS` is the value of the admin role. Tutti identifies users at Entra by `oid` (object ID), not by `sub`, because `sub` is a different value for every application. Web login and native app would otherwise create two users. `OIDC_SCOPES` must not contain a scope of your own API, that belongs in `OIDC_API_SCOPES`.

```
OIDC_PROVIDER=entra
OIDC_ISSUER=https://login.microsoftonline.com/<tenant-id>/v2.0
OIDC_CLIENT_ID=<anwendungs-id>
OIDC_ADMIN_GROUPS=tutti-admins
# optional: nur diese Rollen dürfen hinein (dafür eine zweite App-Rolle anlegen), die Admin-Rolle zählt immer mit
OIDC_REQUIRED_GROUPS=tutti-admins,tutti-nutzer
```

## Authentik

1. Under *Applications → Providers*, create an *OAuth2/OpenID* provider. Client type *confidential*, redirect URI `<BASE_URL>/auth/callback` (mode *strict*), for example `https://noten.example.org/auth/callback`. Under *Signing key*, select a key: Without a key, Authentik signs with HS256 and the client secret and publishes no JWKS, and then the API does not work. Scopes `openid`, `profile`, and `email`. Leave the issuer mode at *per provider* (default), do not set it to *global*, because Tutti derives the discovery URL from the issuer.
2. Under *Applications*, create an application with this provider and a slug, for example `tutti`.
3. Enter the provider's client ID and client secret as `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET`. `OIDC_ISSUER` is the application's issuer `https://<host>/application/o/<slug>/` **with** a trailing slash, otherwise startup aborts.
4. Under *Directory → Groups*, create the group `tutti-admins`, assign the app admins, and enter the name in `OIDC_ADMIN_GROUPS`. Authentik has no scope `groups`: The group names arrive through the default mapping of `profile` in the `groups` claim, which is why Tutti requests only `openid profile email` from Authentik.
5. Who may sign in is restricted through *Bindings* (groups or policies) on the application.

Signing out: Authentik has an `end_session_endpoint` (`/application/o/<slug>/end-session/`), Tutti uses it. Enter the redirect to `<BASE_URL>/auth/logged-out` as an additional redirect URI of the provider if necessary (not conclusively tested).

```
OIDC_PROVIDER=authentik
OIDC_ISSUER=https://auth.example.org/application/o/tutti/
OIDC_CLIENT_ID=<client-id>
OIDC_ADMIN_GROUPS=tutti-admins
```

## Authelia

According to its documentation, the OIDC part of Authelia is still beta. With Authelia only web access works, not the native apps (redirect URI `tutti://oauth`, see [Sign in to the API](api-anmelden.md)). The profile page and `/app` therefore do not offer app setup but point to the browser.

1. In the Authelia configuration, add a client under `identity_providers.oidc.clients`. The `client_secret` is stored there as a digest (pbkdf2, generated with `authelia crypto hash generate pbkdf2`), Tutti gets the plaintext secret as `OIDC_CLIENT_SECRET` in `.env.local`.

```yaml
identity_providers:
  oidc:
    clients:
      - client_id: tutti
        client_name: Tutti
        client_secret: '$pbkdf2-sha512$…'
        public: false
        redirect_uris:
          - https://noten.example.org/auth/callback
        scopes: [openid, profile, email, groups]
        authorization_policy: two_factor
        require_pkce: true
        pkce_challenge_method: S256
        token_endpoint_auth_method: client_secret_basic
```

2. Who may sign in is determined by the client's `authorization_policy`: `two_factor` or a custom policy that allows only certain groups.
3. Create the group `tutti-admins` in Authelia's user database, assign the app admins, and enter the name in `OIDC_ADMIN_GROUPS`.
4. `OIDC_ISSUER` is the root of the Authelia address, for example `https://auth.example.org`. By default, Authelia does not put email and groups in the ID token, Tutti fetches them from the userinfo endpoint at login, nothing needs to be configured for that.

Signing out: Authelia has no `end_session_endpoint` (RP-initiated logout is not supported). On sign-out, therefore, only the session in Tutti ends, the next sign-in asks again with `prompt=login`. The session at Authelia remains.

```
OIDC_PROVIDER=authelia
OIDC_ISSUER=https://auth.example.org
OIDC_CLIENT_ID=tutti
OIDC_ADMIN_GROUPS=tutti-admins
```

## MCP server

The optional [MCP server](mcp.md) for AI assistants needs its own public client at the provider with its own audience (`MCP_OIDC_AUDIENCE`), with PocketID plus an API with the address of the server, with Entra its own app registration. The steps per provider are in [MCP server](mcp.md#providers). Members sign in through it and act with their own permissions. A login with a subject of former service users (`mcp:<name>`) is rejected.

## Who may sign in

The provider decides first: PocketID through the allowed groups on the client, Authentik through bindings on the application, Authelia through the client's `authorization_policy`, Entra through "Assignment required". Tutti additionally checks itself: With `OIDC_REQUIRED_GROUPS`, a sign-in without one of these groups or roles is rejected with `403` before a user is created. The groups from `OIDC_ADMIN_GROUPS` always count as allowed, so that no app admin locks themselves out. If the groups claim is missing, that counts as "in no group". If the userinfo endpoint is then also unreachable, sign-in fails. If only the email address is missing, it continues.
