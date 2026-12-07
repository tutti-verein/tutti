# Profile pictures and image fallback

## Profile pictures from Gravatar

Some providers do not supply a profile picture, Microsoft Entra ID never does, for example. With `GRAVATAR_FALLBACK=true`, Tutti then asks [Gravatar](https://gravatar.com) for the picture belonging to the user's email address on every login. The request runs on the server, the browser never talks to Gravatar. On every login, Gravatar learns the SHA-256 hash of the email address and the address of the server. Anyone who turns the feature on mentions it in their privacy policy. That is why it is off by default.

The same limits apply as for the provider's picture: fixed address `www.gravatar.com`, no redirects, at most 1 MB, only PNG, JPEG, or WebP. If the address has no Gravatar, Tutti deletes a stored picture and shows the initials. If Gravatar cannot be reached, the existing picture stays. A picture from the provider always takes precedence.

## Data protection for the image fallback

The import assistant reads pages first through the text layer and with Tesseract on your own server. Only if `IMPORT_VISION_ENDPOINT` and `IMPORT_VISION_MODEL` are set does it send **the upper part of the page as an image** to that service for pages it could not assign this way, together with the list of known instruments. These image excerpts then leave the server. Use the fallback only if that is acceptable for your sheet music and your service, ideally with an endpoint you run yourself. Tutti does not ship a provider. The response is only a suggestion, which the review form marks as uncertain. On timeout, error, or unusable response, the page stays uncertain.
