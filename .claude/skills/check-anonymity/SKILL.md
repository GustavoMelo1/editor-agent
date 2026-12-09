---
name: check-anonymity
description: Makes sure nothing identifies the anonymous channel's creator — name, email, face, work or university screens — in the speech, on screen, in B-roll and in the video's metadata. Use before rendering or publishing any video, when choosing B-roll or screenshots, when setting up style/anonymity.json, or when the agent stops with "Stopped before rendering because of anonymity".
---

# Check anonymity

Channel rule: **never** a face, name, email, work screen or university screen.
Faceless vlog = first person, hands, setup, voice.

Never write the creator's real terms into a versioned file — this repo will become a public portfolio.
They go only in `style/anonymity.json` (git-ignored).

## What the code already catches (speech only)

`editor/anonymity.py` searches the transcript for the terms in `style/anonymity.json` and for any spoken email.
Hits go to the planner as "must be cut", and after the cuts the agent checks again: if one is still in the
video, it **does not render**. Fix it in `plan.json` and `--resume`. `validate.py` checks the same thing
in the delivered plan. `--ignore-anonymity` exists, but use it only after confirming a false positive.

Friends who play or appear with the creator are protected the same way: their names go in `style/anonymity.json`
too, so they are cut from published videos. The list itself never leaves the PC (git-ignored, never sent anywhere).

Without `style/anonymity.json`, the guard only catches emails. First step: copy the example and fill it in.

## What the code does NOT catch — check by eye

Screen recordings are where it leaks. Before rendering, go through the video looking for:

- [ ] User name in the Windows corner, in the terminal (`C:\Users\<name>`), in the shell prompt, in Git (`user.name`)
- [ ] Email in a browser tab, notification, mail client, VS Code (signed-in account), GitHub
- [ ] Tab, bookmark or window from work, internal systems, VPN, intranet
- [ ] University portal, student card, badge, a document on the desk
- [ ] WhatsApp/Discord notification with a name
- [ ] Face reflection on a dark monitor, phone, window (vlog)
- [ ] Identifiable Wi-Fi name, public IP address, location on a map
- [ ] Metadata of the final file (ffmpeg does not copy the author, but check if exporting through DaVinci)

Found something: cut that stretch (plan) or ask for a blur (goes as a `note` in the plan until there is automatic blur).
Checklist item 10 in `tests/CHECKLIST.md` is the last gate.

## B-roll and screenshots

Always take new screenshots from a test account/profile. Never use a screenshot from inside work, even "with nothing in it".

## Recording (before everything)

OBS tip: a recording profile with a generic Windows user, a clean browser profile, notifications off
(focus mode). Prevention beats any later check.
