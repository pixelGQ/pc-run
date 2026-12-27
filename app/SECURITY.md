# Security of Test Queue

Test Queue is a viewer with one switch. This page says what it may do on your PC, and where the gaps are.

**State:** early. AI agents have reviewed it, no person has.

## Report a hole

[Report it privately](https://github.com/pixelGQ/pc-run/security/advisories/new), or with "Report a vulnerability" on the repository's Security tab. Please do not open a public issue for it.

## What it does

- **It runs as you**, without administrator rights. The installer is for the current user only.
- **It reads** the folders and local ports that you name in the settings, how busy the PC is, and two numbers of Steam in your registry: which game runs, and Steam's process.
- **It writes** its settings, the pause file that you name, its [history](docs/history.md), and one entry for starting with Windows.
- **It sends nothing.** No updates, no statistics, no addresses other than 127.0.0.1.
- **It starts nothing**: no other program, no shell, no test.

## What could go wrong

| Somebody could try to | What stops it |
| --- | --- |
| put harmful text into a job's name | Texts are cut, freed of control characters and only ever set as text. The page has a strict content policy, loads nothing from outside, and may call ten commands |
| let a job show a password from its command line | For the jobs of a machine the window and the history name only the kind of work, such as "Tests", and the file's name of a script. The title of a [status file](docs/status-files.md) is shown as you write it |
| keep your tests waiting for ever | A pause counts for 12 hours at most |

## Known gaps

- The installer is not signed. Compare its SHA-256 with `SHA256SUMS` in the release.
- Whoever may write to the folder of the pause file can pause your tests or end your pause, and whoever may write to a status folder can show made-up jobs. Choose folders in which only you write.
- The window is drawn by WebView2, the browser part of Windows 11. What that tells Microsoft by itself follows the privacy settings of your Windows, not ours.
- The program does not check for a newer version. Watch the releases of the repository.
