# The viewer's page, in parts

The viewer is one HTML page with no build step. Its source is kept here in parts; `viewer.page_html()` joins them in the order of `parts.txt` and serves the result (the local viewer on every load, `dig-a publish` into the static site).

- `head.html`, `body.html`, `tail.html`: the skeleton (the markup, where the styles and the script begin and end).
- `css/NN-area.css`: the styles, one file an area.
- `js/NN-area.js`: the script, one file an area. They are joined into one classic script, so every file sees the others' top-level names; the order matters only for code that runs while the page loads.

Rules:
- A file ends where a top-level statement ends (a test checks that the brackets of each `js` file close).
- A new file is added to `parts.txt` at its place (a test checks that every file here is listed, once).
- Edit the part; never an assembled copy.
