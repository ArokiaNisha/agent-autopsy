# Screenshots to capture

Take exactly these 2 screenshots from a **real run** (needs a working API key on the backend) and save them in this folder with these exact names. They cannot be generated without a real model answer.

| File | What to show |
|---|---|
| `diagnosis.png` | The **Autopsy report** on the Diagnosis tab after analyzing the "Whitespace in tool argument" example: issue title, failure type and confidence badges, root cause, problematic step. Include the schema check line if shown. |
| `before-after.png` | The same result on the **Before / After** tab: original vs improved prompt and original vs corrected tool call. |

Tips: desktop width (about 1440 px), browser zoom 100%, no real secrets or personal data visible, do not edit the result.

## Then turn them on in the main README

Open `README.md`, find `## Screenshots`, delete the `<!--` and `-->` lines around the table, and remove the "not added yet" sentence. `tests/test_repo.py` fails if the README links to an image that does not exist.
