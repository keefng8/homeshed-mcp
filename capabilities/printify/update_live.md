# Printify — Ask to update a live product

## ID
`printify.product.update_live`

## Purpose
Correct a PUBLISHED product's title, description, tags or prices on the owner's Etsy shop without hand edits
(2026-10-08). A call never changes anything: it checks the change and
queues it for the owner. Only on the owner's approval (the Control Panel's approvals bar) is the product edited in
Printify and re-published, with only the changed parts sent to Etsy.

## Parameters
| Name | Required | Notes |
|---|---|---|
| `product_id` | yes | The published product's id (`printify.products.list`). |
| `title` | no | 1-140 characters; empty keeps the title. |
| `description` | no | Up to 5,000 characters; empty keeps it. |
| `tags` | no | The new full list: up to 13, each up to 20 characters. Omit to keep them. |
| `variants` | no | `[{"id": variant id, "price_pence": new price, "enabled": true/false}]` for the variants to reprice or put on / take off sale (2026-10-09, without touching SKUs; every variant off is refused); the others keep theirs. A switch made in Printify meanwhile makes the request stale. |
| `move_print_areas` | no | `[{"position": "back", "x"?, "y"?, "scale"?, "angle"?}]`: move or resize the design already on a print position (2026-11-01: the zip hoodie's back print sat under the hood at y 0.5). `x`, `y` 0-1 are the design's centre (0.5, 0.5 the middle), `scale` 0.05-2.0, `angle` -180 to 180; leave one out to keep it. The same file stays (nothing is uploaded), on every variant that has it, and only on a position with one image. Always the owner's tap: an `owner_approval`, a bot or a sweep grant is refused. A move made in Printify meanwhile makes the request stale. |
| `replace_print_files` | no | `[{"position": "front", "print_file": PNG name from image.print_file}]` (added 2026-11-10): swap the design on a position that has one image for a new file; its place, size and angle stay. The file is uploaded to Printify's media library when asked (nothing public); the swap and re-publish happen only on the owner's own tap (an `owner_approval` is refused). The re-publish also sends Printify's new mockups as the Etsy photos, since the old ones would show the old design; the approval card says so. Not on a position also being moved in the same request. |
| `dry_run` | no | `true`: check everything and return `{"dry_run": true, "published", "changed", "would_ask"}` without uploading or queueing. Works on a draft too (no Etsy check then), to try a change before using it on a live product. |

## Safety
- **Published products only.** A draft is refused (use `printify.product.update`), and so is one Printify has locked
  mid-publish or one already waiting for the owner (a publish or an update).
- **Never re-publishes a listing that's off on Etsy** (the re-activation guard, 2026-10-10:
  on 10 Oct an approved update's re-publish switched the Black Staffy tee back on). The Etsy listing's state is read
  when asked, on approval, and again right before the publish; anything but `active` holds it with "listing is off on
  Etsy: the owner turns it on first", for every client. Etsy unreadable also holds it. Turned off in the seconds between
  the edit and the publish: the edit stays in Printify, unpublished.
- **Backstop.** After each re-publish Etsy is read four times over three minutes (Printify publishes in the
  background). If the listing was off at any point and is on at the end, the owner gets a high-priority push ("Etsy
  listing switched back on").
- **No SKU changes.** Printify matches Etsy orders to products by SKU (R&D, 2026-10-08), so a new SKU on a live
  listing can stop its orders arriving. Any `sku` is refused.
- **Price floor.** The same margin floor (20%, hoodies 15%) as `printify.product.update`.
- **Checked again on approval.** If the product's title, description, tags or the prices being changed differ from
  when it was asked (someone edited it meanwhile), the approval fails and the request stays waiting with the reason:
  decline it and ask again. The edit is built from the product as it is then, so nothing else is sent back stale.
- **Selective publish.** Only the changed parts are published (`title`, `description`, `tags`, `variants`); images,
  key features and the delivery template are left as they are on Etsy. A print area move changes what's printed, not
  the Etsy photos: Printify's own mockups update, the listing's photos stay, so a new hero shot is a separate step. A
  print file replacement is the exception: it also publishes `images`.
- **The owner is told.** Requests waiting for the owner's tap get one phone note per batch (with ids and expiry) and a
  reminder when under 4 hours are left (`approvals_ping.py`, 2026-11-10).
- **Capped and audited.** At most `PRINTIFY_LIVE_UPDATE_DAILY_MAX` approved updates in 24 hours (default 10, counted
  apart from publishes). Each step is in the audit log; the old values are kept in `usage/printify_published.json`.
- **Switches.** The read switch plus "Let apps ask to update live Printify products"
  (`commerce_printify_live_update_enabled`).

## Returns
`{"pending": true, "id", "update": summary, "changed": [fields], "old": {...}, "expires_in_h", "how"}`: the approval
request, not a change on the shop. `{"pending": false, "changed": []}` when the product is already as asked. On
approval the request's result is `{"product_id", "changed", "old", "publishing": true, "note"}`; Printify takes a
minute or two to push it to Etsy.

An app the owner trusts can pass `owner_approval` to run it at once: see `printify/publish.md`, "One approval".
