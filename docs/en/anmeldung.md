# Setting up sign-in

An instance belongs to one club and signs in at exactly one provider. The provider is set in `OIDC_PROVIDER`, setup happens only through environment variables, nothing needs to be changed in the app. Who may sign in is decided first by the provider (assignment or allowed groups on the client). In addition, `OIDC_REQUIRED_GROUPS` lets in only members of certain groups or roles. All providers use authorization code with PKCE, Tutti stores no passwords. The provider only determines who may sign in and who is app admin: a group, for example `tutti-admins`, whose name is set in `OIDC_ADMIN_GROUPS` (with Entra an app role with this value). Members and roles are assigned by the app, see [Roles and permissions](rollen-und-rechte.md). The redirect URI is always `<BASE_URL>/auth/callback`, the sign-out URL `<BASE_URL>/auth/logged-out`. The client secret goes in `.env.local`, never in the `.env`.

## PocketID

1. Under *Administration → OIDC Clients*, create a client `Tutti` with *Add OIDC Client*.
2. Enter `<BASE_URL>/auth/callback` as the callback URL, for example `https://noten.example.org/auth/callback`. Enter `<BASE_URL>/auth/logged-out` as the logout callback URL, otherwise PocketID rejects the redirect after signing out.
3. On the *General* tab, enable the *PKCE* option and save.
4. Enter the client ID and secret as `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET`. `OIDC_ISSUER` is the address of the PocketID instance, for example `https://id.example.org`.
5. Under *Administration → User Groups*, create the admin group, for example `tutti-admins`, add the app admins to it, and enter its technical name (not the display name) in `OIDC_ADMIN_GROUPS`. Tutti needs no other groups.
6. Recommended: On the client under *Allowed User Groups*, select the groups that may sign in. The board or an app admin admits members in the app. Who may sign in is decided by the provider alone, so the client may only allow groups that should end up in Tutti.

The admin role depends only on the `groups` claim of the signed token, never on the email address. The application requests the scope `groups` itself. If the claim is missing, that counts as "in no group": Whoever was app admin no longer is after the next login. Whoever only uses the app or an assistant loses the permission everywhere with the first token that names their groups without an admin group. An empty list counts as well. Entra leaves the claim `roles` out when somebody has no app role: there the permission ends in the browser and in the calendar subscription only with the next login in the browser.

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
5. For the email address: Under *Token configuration → Add optional claim*, choose the token type *ID* and add the claim `email`. If Entra offers to grant the Graph permission `email` as well, confirm it. Entra otherwise does not reliably send `email` in the ID token, not even for members of your own tenant who have a mailbox. Tutti then also asks the userinfo endpoint, but in one observed case the address did not arrive there either, and the member list shows no email address. With the claim, Tutti takes over the address at the member's next sign-in. According to the Microsoft docs, not yet checked on the tenant: whether the claim actually delivers the address in this case. If the address is still missing, sign-in continues without it. Entra only sends `email` if the *Email* field (`mail`) of the user is filled in, which is often not the case for accounts without a mailbox. If the sign-in name (UPN) equals the real mail address, Tutti takes `preferred_username` or `upn` instead with `OIDC_EMAIL_FROM_USERNAME=true`. This is fine with Entra ID because the administrator assigns the UPN and users cannot change it themselves. Do not set the switch for providers where users can edit their sign-in name: the address is also used to find a user (for example as new owner) and appears in the API, so someone could impersonate another person. Every member sees under *My profile* whether an address arrives and where it comes from.
6. For the member's photo (default, `OIDC_GRAPH_PHOTO=true`): Under *API permissions → Add a permission → Microsoft Graph → Delegated permissions*, add `User.Read` (often already present on new registrations) and grant consent. Add the permission **before updating** to this version and grant it for the whole tenant under *Grant admin consent*. Tutti requests `User.Read` at login and uses the access token only to fetch the member's own photo. Without the consent, Entra decides at sign-in: if the user may consent themselves, they see an additional consent page. If user consent is blocked in the tenant, the login fails with "Admin approval required" before Tutti sees it. Anyone who does not want to grant the permission sets `OIDC_GRAPH_PHOTO=false`. Details in [Profile pictures](profilbilder.md#photo-from-microsoft-entra-id).
7. `OIDC_ISSUER` is the v2.0 issuer of exactly one tenant, with the tenant ID (GUID) and without a trailing slash. Otherwise startup aborts. `OIDC_ADMIN_GROUPS` is the value of the admin role. Tutti identifies users at Entra by `oid` (object ID), not by `sub`, because `sub` is a different value for every application. Web login and native app would otherwise create two users. `OIDC_SCOPES` must not contain a scope of your own API, that belongs in `OIDC_API_SCOPES`.

```
OIDC_PROVIDER=entra
OIDC_ISSUER=https://login.microsoftonline.com/<tenant-id>/v2.0
OIDC_CLIENT_ID=<application-id>
OIDC_ADMIN_GROUPS=tutti-admins
# optional: only these roles may sign in (create a second app role for this); the admin role always counts
OIDC_REQUIRED_GROUPS=tutti-admins,tutti-nutzer
```

## Peculiarities of Microsoft Entra ID

Entra ID behaves differently from PocketID, Authentik and Authelia in a few places. The points here explain what stands out during setup, and when not to look for a bug in Tutti. What Tutti does is backed by the code. Statements about Entra itself that have not yet been checked on a tenant carry the note "according to the Microsoft docs, not yet checked on the tenant".

### Difference from PocketID

- **Sign-in:** PocketID issues refresh tokens without a fixed upper limit, so the MCP sign-in of an assistant lasts there. Entra limits tokens, and tenant policies can force a new sign-in. Having to sign in again after some time is therefore expected with Entra and not a fault of Tutti.
- **Picture and address:** PocketID delivers `picture` and `email` as claims. With Entra the picture only comes through Microsoft Graph, and `email` only when the *Email* field of the user is filled.
- **Groups:** Entra issues groups only as object IDs. Tutti therefore reads app roles from the `roles` claim (see [Microsoft Entra ID](#microsoft-entra-id), step 3).

### Email address

- The scopes `openid`, `profile`, `email` and `offline_access` are not enough on their own. Entra sends the `email` claim only when the attribute *Email* (`mail`) of the user is filled. For plain Entra accounts without a mailbox or Microsoft 365 licence it is often empty, even when the sign-in name (UPN) looks like an address.
- As a substitute, Tutti takes the claim `preferred_username` or `upn` with `OIDC_EMAIL_FROM_USERNAME=true`. That only works when the UPN is the real address. The conditions are in [Configuration](konfiguration.md) and in step 5 above.
- The optional claim `email` for the ID token is added under *Token configuration* of the app registration. Every member sees under *My profile* whether and from where an address arrives.
- Without an address the Gravatar fallback does not work and the initials remain.

### Profile picture

- Entra sets the claim `picture` to an address at Microsoft Graph. The picture is only available with a Graph token with `User.Read`. Tutti never fetches an address outside the host of the issuer. With Entra that is expected and stays silent, with other providers the log shows a warning "Picture claim ignored".
- Tutti fetches the photo itself through Graph (`OIDC_GRAPH_PHOTO`, on by default). For that, `User.Read` must be added as a delegated permission and admin consent granted **before the update**. Otherwise every user sees a consent page, or the login fails when the tenant blocks user consent. The steps are in step 6 above, the details in [Profile pictures](profilbilder.md#photo-from-microsoft-entra-id). According to the Microsoft docs, not yet checked on the tenant: whether Entra shows a consent page or rejects the login for `User.Read` without admin consent depends on the consent settings of the tenant.
- Without a photo in Entra, Tutti asks Gravatar (with `GRAVATAR_FALLBACK=true`, privacy note in [Profile pictures](profilbilder.md#profile-pictures-from-gravatar)). A picture uploaded by the member (`PROFILE_PICTURE_UPLOAD`) takes precedence over all sources, see [Profile pictures](profilbilder.md#uploading-your-own-picture).

### MCP sign-in

The steps for the app registration `Tutti MCP` are in [MCP server](mcp.md#microsoft-entra-id). These points decide how long a sign-in lasts:

- **Platform type of the redirect URI:** The assistant is a public client, so the URI belongs on the platform *Public client/native (mobile and desktop)*, with *Allow public client flows* = *Yes*. According to the Microsoft docs, not yet checked on the tenant: if the same URI is on the platform *Single-page application*, the refresh token expires after 24 hours. With a public client it lasts considerably longer (up to 90 days with use). The platform *Web* demands a client secret, which an assistant does not have.
- **`offline_access`:** The scope belongs in `MCP_OIDC_SCOPES`, and the assistant must request it. Otherwise Entra issues no refresh token and the sign-in ends with the lifetime of the access token. Claude requests it (checked on the tenant).
- **Renewal without a scope:** Claude renews the token without naming a scope, and Entra refuses that (`AADSTS90009`, checked on the tenant). The MCP server adds it, so renewals go through it, see [Renewing the sign-in with Entra ID](mcp.md#renewing-the-sign-in-with-entra-id).
- **Admin consent:** The scope `https://<host>/mcp/access` needs admin consent (step 3 of the guide), otherwise Entra asks every member individually.
- **Lifetime of access tokens:** According to the Microsoft docs, not yet checked on the tenant: access tokens last about 60 to 90 minutes. After that the server answers `401` and the log shows "API token refused" with a note about an expired token. That is normal and not a fault: the assistant gets a new access token with the refresh token.
- **Tenant policies:** According to the Microsoft docs, not yet checked on the tenant: Conditional Access with *sign-in frequency*, token lifetime policies and the security defaults can force a new sign-in, even with a valid token. A reset password invalidates refresh tokens.
- **Narrowing down frequent sign-ins:** First look up the error code in the sign-in log under *Non-interactive user sign-ins*. With `90009`, add the connector again and check the forwarding in the proxy. Otherwise check the platform type of the redirect URI, then `offline_access` in `MCP_OIDC_SCOPES`, then the policies of the tenant.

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

## Exception: secret calendar link

Sign-in otherwise runs only through OIDC. The link of the calendar subscription (`/calendar/<token>.ics`) is a deliberate exception: it releases only a few entries (title, day or time, place) and only for reading, the member can renew or delete it at any time, and the permissions are checked again on every fetch. See [Calendar subscription](betrieb.md#calendar-subscription).

## Access link

Applies to groups with the module "Member records" (#713). There the members of a group are not taken in by hand any more, they come from the card index: whoever is linked to a login and has a running area of the group is a member (with the default role); when the area ends, the membership ends. The link between a login and a person is made in two ways, never automatically by name or e-mail address:

- **Access link.** Whoever holds `mitglieder.bearbeiten` creates a personal link on the master sheet of a person (or through the API, [endpoints](api/endpunkte.md); an AI assistant creates none, #1078) and hands it to the person. They open `/register/link/<token>`, sign in with the provider (the usual way, then back to the page) and confirm "You are <name>, member no. <n>?". Only the confirmation links the login to the person, adds it to the groups of their areas and writes an entry to the history of the person and the audit log of the group.
- **By hand.** Whoever holds `mitglieder.bearbeiten` picks a login on the master sheet from the list of people who signed in and have no person yet (service accounts are missing), and cuts the link again if needed. The list suggests by name and never links by itself. When the link is cut, the memberships the member administration made end; memberships made by hand stay.

The link is random (256 bit), works once and for 14 days and can be revoked; a new link replaces the old one. Tutti stores only the hash, the token is in the clear once, in the answer that creates the link (API: `POST …/register/people/{person_id}/access-link`). An unknown, expired, used or revoked link shows the same "not found" page. When the login is linked to another person of the club already, or the person to another login, the confirmation stops without naming anybody; the link stays valid. The same goes for somebody without `mitglieder.beitraege` who wants to use a link they made themselves for a person with stored bank data (#1240). The card index brings the memberships up to date after every change of the areas, at sign-in and once a day (for areas that begin or end by the calendar). The page with the new link offers a print sheet as PDF with QR code, link and instructions to hand over; it can only be made there, while the token is visible.

Whoever switches the module on in a group takes all existing members of the group into the card index (one person per login, status "Aktiv" and the area of the group from today) so that nobody loses access. Temporary helpers and guests who do not belong to the club get a card index entry too (status "Aushilfe" or "Gast").

## Who may sign in

The provider decides first: PocketID through the allowed groups on the client, Authentik through bindings on the application, Authelia through the client's `authorization_policy`, Entra through "Assignment required". Tutti additionally checks itself: With `OIDC_REQUIRED_GROUPS`, a sign-in without one of these groups or roles is rejected with `403` before a user is created. The groups from `OIDC_ADMIN_GROUPS` always count as allowed, so that no app admin locks themselves out. If the groups claim is missing, that counts as "in no group". If the userinfo endpoint is then also unreachable, sign-in fails. If only the email address is missing, it continues. An address, name and picture that Tutti already knows stay as long as the provider could not be asked. If the provider itself reports no address, it is removed.
