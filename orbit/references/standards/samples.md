# Samples and demos

Any page whose content is not real data (a demo, a mock-up, a template
filled with invented values) must say so at a glance, so it is never mistaken
for a record. Give its filename a `SAMPLE_` prefix and mark the page itself
visibly as a sample, for example with a watermark stylesheet linked by one
`<link rel="stylesheet" href="…">` line. The concrete stylesheet is a per-user
add-on: set its location as `sample_stylesheet` in `~/.config/orbit/orbit.yaml`, link it rather than
copying or restyling it, and leave changes to the stylesheet to its owner.
