# Profile pictures and image fallback

## Order of the sources

The same order applies to every provider: a picture the member uploaded (`manual`), then the picture of the sign-in service (`idp`), then Gravatar (`gravatar`, only with `GRAVATAR_FALLBACK=true`), then the initials. Tutti remembers the source on the user. A login never touches an uploaded picture: it is neither replaced nor deleted, not even when the provider or Gravatar supplies a picture. Pictures stored before the source was recorded have no source at first and are classified at the next login. Tutti neither shrinks nor enlarges pictures of the provider or Gravatar, a small picture stays small.

## Uploading your own picture

Every member can upload their own picture under "My profile" and remove it again. It takes precedence over all other sources (provider, Gravatar) and stays until the member removes it: no login replaces or deletes it. The page names the source ("uploaded by yourself").

- **Checks:** Tutti recognises PNG, JPEG and WebP by their content, not by the file name. It refuses SVG, damaged files, pictures over 1 MB and pictures with more than 25 million pixels. The page shows the reason.
- **Shrinking:** Tutti redraws the picture and shrinks it to at most 256 pixels on the longer edge. A smaller picture is never enlarged. The aspect ratio is kept, no cropping is needed because the interface fits the picture into a circle. Redrawing drops metadata such as the location of a photo, the orientation of the camera is applied.
- **Removing:** "Remove picture" deletes the own picture. The next login fetches the picture of the provider or Gravatar again, where enabled; otherwise the initials appear.
- **Switching off:** `PROFILE_PICTURE_UPLOAD=false` (default `true`) for clubs that want only pictures from the sign-in service. The controls are then missing and uploading answers 404 (web and API). Pictures already uploaded stay visible and the member can still remove them.
- **Apps:** `PUT /api/v1/me/avatar` uploads a picture, `DELETE /api/v1/me/avatar` removes it, see [API](api/endpunkte.md#put-apiv1meavatar).
- **Privacy:** The picture is stored only on the server of this installation (under `users/<user id>/` in the file store) and shown only to members who share a group with the member. It goes to no third party.

## Photo from Microsoft Entra ID

With `OIDC_PROVIDER=entra`, Tutti fetches the member's photo from Microsoft Graph (`https://graph.microsoft.com/v1.0/me/photo/$value`). That only works with an access token for Graph. The token the login delivers anyway is not enough, because it is valid for the app itself and not for Graph. Tutti therefore additionally requests the scope `User.Read` on the web login (delegated permission, see [Setting up sign-in](anmeldung.md#microsoft-entra-id)) and fetches the photo with the access token of that login. The browser never talks to Graph.

- **Setting:** `OIDC_GRAPH_PHOTO` (default `true`). `false` skips the scope and the request, and the `picture` claim is passed over quietly again (see below) with Gravatar if needed. It is meant for tenants that do not want to grant the `User.Read` permission. Without `OIDC_FETCH_PICTURE=true`, Tutti fetches nothing from Graph. An `OIDC_SCOPES` that the operator sets is used as given: without `User.Read` in it there is no photo.
- **Limits:** Tutti calls only this one address, only with `OIDC_PROVIDER=entra`, without redirects, with at most 1 MB and a 5 second timeout, and accepts only PNG, JPEG, or WebP judged by the content. The token is used for this request only; Tutti never stores or logs it.
- **If the member has no photo** (Graph answers 404), the next source applies: Gravatar if switched on, otherwise the initials. A stored picture of the provider is then deleted.
- **Before updating** to this version, add the delegated permission `User.Read` (Microsoft Graph) to the app registration and grant admin consent, otherwise set `OIDC_GRAPH_PHOTO=false`. Without consent the user sees a consent page at login. If user consent is blocked in the tenant, the login fails with "Admin approval required" before Tutti sees it.
- **If the tenant restricts access** (401 or 403), Graph does not answer with a picture, or the request takes too long: the login goes on undisturbed and an existing picture stays. Only when there is no picture yet does Tutti ask the next source (Gravatar). The log gets a warning without the token.

## Profile pictures from Gravatar

Some providers do not supply a profile picture that Tutti can fetch, Microsoft Entra ID never does, for example. With `GRAVATAR_FALLBACK=true`, Tutti then asks [Gravatar](https://gravatar.com) for the picture belonging to the user's email address on every login. The request runs on the server, the browser never talks to Gravatar. On every login, Gravatar learns the SHA-256 hash of the email address and the address of the server. Anyone who turns the feature on mentions it in their privacy policy. That is why it is off by default.

The same limits apply as for the provider's picture: fixed address `www.gravatar.com`, no redirects, at most 1 MB, only PNG, JPEG, or WebP. If the address has no Gravatar, Tutti deletes a stored picture and shows the initials. If Gravatar cannot be reached, the existing picture stays. A picture from the provider, and even more so an uploaded one, always takes precedence.

A `picture` claim whose address is not on the host of `OIDC_ISSUER` also counts as "no picture". Tutti never fetches such an address. With `GRAVATAR_FALLBACK=true` it then asks Gravatar; without the fallback, the existing picture stays and the log contains a warning. Microsoft Entra ID always names its photo in Microsoft Graph in the claim (`https://graph.microsoft.com/v1.0/me/photo/$value`), which can only be fetched with an access token for Graph. With `OIDC_PROVIDER=entra`, Tutti therefore passes over this address without a warning, unless `OIDC_GRAPH_PHOTO` fetches the photo itself anyway (see above).

Gravatar needs the user's email address. Entra ID only sends the `email` claim if the "Email" field (`mail`) of the user is filled in and the app registration requests the optional `email` claim in the ID token. Without an address, the initials stay. All peculiarities of Entra ID (email, photo, consent) are collected in [Peculiarities of Microsoft Entra ID](anmeldung.md#peculiarities-of-microsoft-entra-id).

A `picture` claim whose address is not on the host of `OIDC_ISSUER` also counts as "no picture". Tutti never fetches such an address. With `GRAVATAR_FALLBACK=true` it then asks Gravatar; without the fallback, the existing picture stays and the log contains a warning. Microsoft Entra ID always names its photo in Microsoft Graph in the claim (`https://graph.microsoft.com/v1.0/me/photo/$value`), which can only be fetched with an access token for Graph. With `OIDC_PROVIDER=entra`, Tutti therefore passes over this address without a warning.

Gravatar needs the user's email address. Entra ID only sends the `email` claim if the "Email" field (`mail`) of the user is filled in and the app registration requests the optional `email` claim in the ID token. Without an address, the initials stay.

## Data protection for the image fallback

The import assistant reads pages first through the text layer and with Tesseract on your own server. Only if `IMPORT_VISION_ENDPOINT` and `IMPORT_VISION_MODEL` are set does it send **the upper part of the page as an image** to that service for pages it could not assign this way, together with the list of known instruments. These image excerpts then leave the server. Use the fallback only if that is acceptable for your sheet music and your service, ideally with an endpoint you run yourself. Tutti does not ship a provider. The response is only a suggestion, which the review form marks as uncertain. On timeout, error, or unusable response, the page stays uncertain.
