//! The settings file. Every value is checked by itself: a wrong one is left out and named, the rest stays in use.
//! Without a file nothing is set up, and the program shows the memory only.

use crate::text;
use serde::Serialize;
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::fs::File;
use std::io::{self, Read};
use std::path::{Path, PathBuf};

pub(crate) const MAX_BYTES: u64 = 512 * 1024;
const MAX_PROJECTS: usize = 40;
const MAX_SOURCES: usize = 12;
/// A terabyte: more is a slip of the pen.
pub const MAX_MB: u32 = 1_048_576;
const MAX_SHAPES: usize = 64;
const MAX_PATH_DATA: usize = 8000;

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub enum Language {
    /// That of Windows.
    #[default]
    Auto,
    Russian,
    English,
}

impl Language {
    const ALL: [Self; 3] = [Self::Auto, Self::Russian, Self::English];

    /// As it stands in the file.
    pub fn word(self) -> &'static str {
        match self {
            Self::Auto => "auto",
            Self::Russian => "ru",
            Self::English => "en",
        }
    }

    pub fn named(word: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|language| language.word() == word)
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct Settings {
    pub language: Language,
    /// Any number of connectors, each of one kind; see `source`.
    pub sources: Vec<Connector>,
    pub pause_file: Option<PathBuf>,
    /// Those who start tests read the pause file. Until then the program does not offer to write one.
    pub pause_readers_installed: bool,
    /// A pause of its own while a game of Steam runs.
    pub pause_while_playing: bool,
    pub projects: BTreeMap<String, Project>,
    /// The places of wrong values, such as `projects[1].color`.
    pub problems: Vec<String>,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            language: Language::Auto,
            sources: Vec::new(),
            pause_file: None,
            pause_readers_installed: false,
            pause_while_playing: true,
            projects: BTreeMap::new(),
            problems: Vec::new(),
        }
    }
}

/// One place that knows about jobs.
#[derive(Clone, Debug, PartialEq)]
pub struct Connector {
    pub name: String,
    pub kind: Kind,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Kind {
    /// A folder with one file for each job, for any script; see `docs/status-files.md`.
    Status { folder: PathBuf },
    /// A shared queue that keeps its state in the names of files.
    Queue { folder: PathBuf },
    /// A test machine that greets every connection to a port of this PC with its jobs.
    Greeting(Machine),
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Machine {
    pub port: u16,
    /// Whose the machine is, and its jobs where `owners` does not say otherwise.
    pub project: String,
    /// The beginning of an owner's name and the project of those jobs, the longest first; the first that fits counts.
    pub owners: Vec<(String, String)>,
    /// What the machine takes of the PC's memory while it is on.
    pub memory_mb: Option<u32>,
}

impl Kind {
    pub fn word(&self) -> &'static str {
        match self {
            Self::Status { .. } => "status",
            Self::Queue { .. } => "queue",
            Self::Greeting(_) => "greeting",
        }
    }

    /// Where it is, for people: the folder or the address.
    pub fn place(&self) -> String {
        match self {
            Self::Status { folder } | Self::Queue { folder } => folder.display().to_string(),
            Self::Greeting(machine) => format!("127.0.0.1:{}", machine.port),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Project {
    pub name: String,
    /// `#rrggbb`, or `ink`: dark on light and light on dark.
    pub color: String,
    pub mark: Option<Mark>,
}

/// A drawing in one colour inside a tile of 24 x 24. It is a list of shapes and not SVG text,
/// so that nothing but shapes can get into the page.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Mark {
    /// Place in the tile: x, y, width, height.
    pub place: [f64; 4],
    /// The part of the drawing that is shown: x, y, width, height.
    pub view: [f64; 4],
    pub shapes: Vec<Shape>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Shape {
    Path {
        data: String,
        evenodd: bool,
    },
    /// x, y, width, height, radius of the corners; degrees and the point to turn around.
    Rect {
        at: [f64; 5],
        turn: Option<[f64; 3]>,
    },
}

impl Settings {
    /// A missing file gives the defaults, one that cannot be read or is no JSON the defaults and a problem.
    pub fn load(path: &Path) -> Self {
        match read(path) {
            Ok(text) => Self::parse(&text),
            Err(error) if error.kind() == io::ErrorKind::NotFound => Self::default(),
            Err(_) => Self::unreadable(),
        }
    }

    pub fn parse(text: &str) -> Self {
        object(text).map_or_else(Self::unreadable, |file| Reader::default().settings(&file))
    }

    fn unreadable() -> Self {
        Self { problems: vec!["settings.json".into()], ..Self::default() }
    }

    pub fn is_unreadable(&self) -> bool {
        self.problems == Self::unreadable().problems
    }

    /// A first file: one status folder, and nothing else to know.
    pub fn starter(folder: &Path, language: Language) -> String {
        let file = json!({
            "language": language.word(),
            "sources": [{"kind": "status", "name": "Status folder", "folder": folder}],
            "projects": [],
        });
        format!("{file:#}\n")
    }

    pub fn can_pause(&self) -> bool {
        self.pause_readers_installed && self.pause_file.is_some()
    }
}

/// The text of a settings file and what it says; None when there is none or it is no JSON. An error when nobody can tell now, as
/// another program holds it.
pub(crate) fn load(path: &Path) -> io::Result<Option<(String, Value)>> {
    match read(path) {
        Ok(text) => Ok(object(&text).map(|file| (text, file))),
        Err(error) => match error.kind() {
            io::ErrorKind::NotFound | io::ErrorKind::InvalidData | io::ErrorKind::FileTooLarge => Ok(None),
            _ => Err(error),
        },
    }
}

pub(crate) fn object(text: &str) -> Option<Value> {
    // Editors on Windows may put a byte order mark in front.
    let file: Value = serde_json::from_str(text.trim_start_matches('\u{feff}')).ok()?;
    (file.is_object() && text.len() as u64 <= MAX_BYTES).then_some(file)
}

fn read(path: &Path) -> io::Result<String> {
    let mut text = String::new();
    let size = File::open(path)?.take(MAX_BYTES + 1).read_to_string(&mut text)?;
    if size as u64 > MAX_BYTES {
        return Err(io::ErrorKind::FileTooLarge.into());
    }
    Ok(text)
}

/// Reads one value after the other and remembers which ones were wrong.
#[derive(Default)]
struct Reader {
    problems: Vec<String>,
}

impl Reader {
    fn settings(mut self, file: &Value) -> Settings {
        let settings = Settings {
            language: self.value(file, "", "language", |value| Language::named(value.as_str()?)).unwrap_or_default(),
            sources: self.sources(file),
            pause_file: self.value(file, "", "pause_file", |value| {
                local_path(value).filter(|path| path.extension().is_some_and(|end| end.eq_ignore_ascii_case("json")))
            }),
            pause_readers_installed: self.value(file, "", "pause_readers_installed", Value::as_bool).unwrap_or(false),
            pause_while_playing: self.value(file, "", "pause_while_playing", Value::as_bool).unwrap_or(true),
            projects: self.projects(file),
            problems: Vec::new(),
        };
        Settings { problems: self.problems, ..settings }
    }

    /// None for a value that is missing, null or wrong; only the last one is a problem.
    fn value<T>(&mut self, from: &Value, place: &str, name: &str, check: impl Fn(&Value) -> Option<T>) -> Option<T> {
        let value = from.get(name).filter(|value| !value.is_null())?;
        let checked = check(value);
        if checked.is_none() {
            self.problems.push(format!("{place}{name}"));
        }
        checked
    }

    /// A connector without its folder or port is left out; so is a second one for the same place.
    fn sources(&mut self, file: &Value) -> Vec<Connector> {
        let mut sources: Vec<Connector> = Vec::new();
        for (number, item) in self.list(file, "sources", MAX_SOURCES).iter().enumerate() {
            let place = format!("sources[{number}].");
            let name = self.value(item, &place, "name", name);
            let Some(kind) = self.kind(item, &place) else { continue };
            if sources.iter().any(|other| other.kind.place().eq_ignore_ascii_case(&kind.place())) {
                self.problems.push(format!("sources[{number}]"));
                continue;
            }
            sources.push(Connector { name: name.unwrap_or_else(|| kind.word().into()), kind });
        }
        sources
    }

    fn kind(&mut self, item: &Value, place: &str) -> Option<Kind> {
        match item.get("kind").and_then(Value::as_str) {
            Some("status") => Some(Kind::Status { folder: self.needed(item, place, "folder", local_path)? }),
            Some("queue") => Some(Kind::Queue { folder: self.needed(item, place, "folder", local_path)? }),
            Some("greeting") => Some(Kind::Greeting(Machine {
                port: self.needed(item, place, "port", |value| {
                    value.as_u64()?.try_into().ok().filter(|port| *port >= 1024)
                })?,
                project: self
                    .value(item, place, "project", |value| text::key(value.as_str()?))
                    .unwrap_or_else(|| "?".into()),
                owners: self.value(item, place, "owners", owners).unwrap_or_default(),
                memory_mb: self.value(item, place, "memory_mb", |value| {
                    value.as_u64()?.try_into().ok().filter(|mb| (1..=MAX_MB).contains(mb))
                }),
            })),
            _ => {
                self.problems.push(format!("{place}kind"));
                None
            }
        }
    }

    fn needed<T>(&mut self, from: &Value, place: &str, name: &str, check: impl Fn(&Value) -> Option<T>) -> Option<T> {
        let checked = from.get(name).and_then(check);
        if checked.is_none() {
            self.problems.push(format!("{place}{name}"));
        }
        checked
    }

    fn list(&mut self, file: &Value, name: &str, limit: usize) -> Vec<Value> {
        let mut list = self.value(file, "", name, |value| value.as_array().cloned()).unwrap_or_default();
        if list.len() > limit {
            self.problems.push(name.into());
            list.truncate(limit);
        }
        list
    }

    fn projects(&mut self, file: &Value) -> BTreeMap<String, Project> {
        let mut projects = BTreeMap::new();
        for (number, item) in self.list(file, "projects", MAX_PROJECTS).iter().enumerate() {
            let place = format!("projects[{number}].");
            let key = self.needed(item, &place, "key", |value| text::key(value.as_str()?));
            let name = self.value(item, &place, "name", name);
            let color = self.value(item, &place, "color", color).unwrap_or_else(|| "ink".into());
            let mark = self.value(item, &place, "mark", mark);
            let Some(key) = key else { continue };
            if projects.contains_key(&key) {
                self.problems.push(format!("{place}key"));
                continue;
            }
            projects.insert(key.clone(), Project { name: name.unwrap_or(key), color, mark });
        }
        projects
    }
}

fn name(value: &Value) -> Option<String> {
    Some(text::clean(value.as_str()?, 40)).filter(|name| !name.is_empty())
}

/// `{"shop-": "shop"}`, sorted so that the longest beginning stands first.
fn owners(value: &Value) -> Option<Vec<(String, String)>> {
    let list = value.as_object().filter(|list| list.len() <= MAX_PROJECTS)?;
    let one = |(start, project): (&String, &Value)| {
        let start = Some(text::clean(start, 40)).filter(|start| !start.is_empty())?;
        Some((start, text::key(project.as_str()?)?))
    };
    let mut owners: Vec<_> = list.iter().map(one).collect::<Option<_>>()?;
    owners.sort_by_key(|(start, _)| std::cmp::Reverse(start.len()));
    Some(owners)
}

/// A whole path on a disk of this PC. Shares of other computers and devices (`\\...`) are refused, as is `..`.
fn local_path(value: &Value) -> Option<PathBuf> {
    let text = value.as_str()?;
    let bytes = text.as_bytes();
    let on_a_disk =
        bytes.len() > 3 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' && matches!(bytes[2], b'\\' | b'/');
    let rest = if on_a_disk {
        &text[3..]
    } else if cfg!(unix) && text.starts_with('/') {
        &text[1..]
    } else {
        return None;
    };
    let fits = text.len() <= 240
        && rest.split(['\\', '/']).all(|part| {
            !part.is_empty()
                && part != "."
                && part != ".."
                && !part.ends_with(['.', ' '])
                && !part.chars().any(|char| char.is_control() || "<>:\"|?*".contains(char))
        });
    fits.then(|| PathBuf::from(text))
}

fn color(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    let hex = text.len() == 7 && text.starts_with('#') && text[1..].bytes().all(|byte| byte.is_ascii_hexdigit());
    (hex || text == "ink").then(|| text.to_ascii_lowercase())
}

fn mark(value: &Value) -> Option<Mark> {
    let list = value.get("shapes")?.as_array().filter(|list| (1..=MAX_SHAPES).contains(&list.len()))?;
    let mark = Mark {
        place: numbers(value.get("place")?)?,
        view: numbers(value.get("view")?)?,
        shapes: list.iter().map(shape).collect::<Option<_>>()?,
    };
    let [x, y, width, height] = mark.place;
    let inside = x >= 0.0 && y >= 0.0 && width > 0.0 && height > 0.0 && x + width <= 24.0 && y + height <= 24.0;
    (inside && mark.view[2] > 0.0 && mark.view[3] > 0.0).then_some(mark)
}

fn shape(value: &Value) -> Option<Shape> {
    if let Some(data) = value.get("path") {
        let data = data.as_str()?;
        let drawing = data.bytes().all(|byte| b"MmLlHhVvCcSsQqTtAaZz0123456789 ,.+-eE".contains(&byte));
        let fits = (1..=MAX_PATH_DATA).contains(&data.len()) && drawing;
        let evenodd = value.get("evenodd").map_or(Some(false), Value::as_bool)?;
        return fits.then(|| Shape::Path { data: data.into(), evenodd });
    }
    let at: [f64; 5] = numbers(value.get("rect")?)?;
    let turn = value.get("turn").map_or(Some(None), |turn| numbers(turn).map(Some))?;
    at[2..].iter().all(|number| *number >= 0.0).then_some(Shape::Rect { at, turn })
}

fn numbers<const N: usize>(value: &Value) -> Option<[f64; N]> {
    let list: Vec<f64> = value.as_array()?.iter().map(Value::as_f64).collect::<Option<_>>()?;
    list.iter().all(|number| number.abs() <= 100_000.0).then_some(list)?.try_into().ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn everything_set() {
        let settings = Settings::parse(include_str!("../../settings.example.json"));
        assert_eq!(settings.problems, Vec::<String>::new());
        assert!(!settings.can_pause());
        assert_eq!(settings.sources.len(), 3);
        assert_eq!(settings.sources[0].kind, Kind::Status { folder: "C:\\Tests\\status".into() });
        assert_eq!(
            settings.sources[2].kind,
            Kind::Greeting(Machine {
                port: 45000,
                project: "shop".into(),
                owners: vec![("blog-".into(), "blog".into())],
                memory_mb: Some(4096)
            })
        );
        assert_eq!(settings.projects.len(), 2);
        assert_eq!(settings.projects["shop"].color, "#2f7d5b");
        assert_eq!(settings.projects["shop"].mark.as_ref().unwrap().shapes.len(), 2);
    }

    #[test]
    fn nothing_set() {
        assert_eq!(Settings::load(Path::new("/no/such/file")), Settings::default());
        assert_eq!(Settings::parse("{}"), Settings::default());
        assert!(!Settings::default().can_pause());
        for broken in ["", "{", "[]", "7"] {
            assert_eq!(Settings::parse(broken).problems, ["settings.json"]);
        }
        assert_eq!(Settings::parse("\u{feff}{\"language\":\"ru\"}").language, Language::Russian);
    }

    #[test]
    fn a_wrong_value_is_named_and_the_rest_stays() {
        let settings = Settings::parse(
            r##"{"language":"xx","pause_file":"C:\\Tests\\pause.json","pause_readers_installed":true,
            "sources":[{"kind":"greeting","port":80},{"kind":"status","folder":"..\\queue"},{"kind":"status"},{"kind":"x"},7,
              {"kind":"status","folder":"C:\\Tests\\a"},{"kind":"queue","folder":"c:\\tests\\A"},
              {"kind":"greeting","name":5,"port":4000,"memory_mb":-1}],
            "projects":[{"key":"a","color":"red"},{"key":"a"},{"name":"b"},{"key":" \u200b"},{"key":"e","name":"E\u202e","mark":{"shapes":[]}},3]}"##,
        );
        assert_eq!(
            settings.problems,
            [
                "language",
                "sources[0].port",
                "sources[1].folder",
                "sources[2].folder",
                "sources[3].kind",
                "sources[4].kind",
                "sources[6]",
                "sources[7].name",
                "sources[7].memory_mb",
                "projects[0].color",
                "projects[1].key",
                "projects[2].key",
                "projects[3].key",
                "projects[4].mark",
                "projects[5].key"
            ]
        );
        assert!(settings.can_pause());
        assert_eq!(settings.sources.iter().map(|source| &*source.name).collect::<Vec<_>>(), ["status", "greeting"]);
        assert_eq!(settings.projects.keys().collect::<Vec<_>>(), ["a", "e"]);
        assert_eq!(settings.projects["a"].color, "ink");
        assert_eq!(settings.projects["e"].name, "E");
    }

    #[test]
    fn owners_name_projects() {
        let owners = |text: &str| super::owners(&serde_json::from_str(text).unwrap());
        let pair = |start: &str, project: &str| (start.to_string(), project.to_string());
        assert_eq!(
            owners(r#"{"b":"Blog","blog-shop":"shop"}"#),
            Some(vec![pair("blog-shop", "shop"), pair("b", "blog")])
        );
        assert_eq!(owners("{}"), Some(vec![]));
        for bad in ["[]", r#"{"":"shop"}"#, r#"{"a":""}"#, r#"{"a":1}"#] {
            assert_eq!(owners(bad), None, "{bad}");
        }
    }

    #[test]
    fn the_first_file_is_read_as_it_is_written() {
        let settings = Settings::parse(&Settings::starter(Path::new("C:\\Users\\Имя\\status"), Language::English));
        assert!(settings.problems.is_empty() && settings.language == Language::English);
        assert_eq!(settings.sources[0].kind.place(), "C:\\Users\\Имя\\status");
    }

    #[test]
    fn paths() {
        let path = |text: &str| local_path(&Value::from(text));
        assert!(path("C:\\Tests\\queue 1").is_some());
        assert!(path("d:/tests").is_some());
        for bad in [
            "",
            "C:",
            "C:\\",
            "queue",
            "\\Tests",
            "\\\\server\\share\\queue",
            "\\\\.\\pipe\\x",
            "\\\\?\\C:\\x",
            "C:\\a\\..\\b",
            "C:\\a\\\\b",
            "C:\\a:stream",
            "C:\\a*",
            "C:\\a\0b",
            "C:\\a ",
            "https://example.org/x",
        ] {
            assert!(path(bad).is_none(), "{bad}");
        }
        assert!(path(&format!("C:\\{}", "a".repeat(300))).is_none());
        assert!(Settings::parse(r#"{"pause_file":"C:\\Tests\\notes.txt"}"#).pause_file.is_none());
    }

    #[test]
    fn marks_hold_shapes_only() {
        let mark = |shapes: &str| {
            let text = format!(r#"{{"place":[4,4,16,16],"view":[0,0,10,10],"shapes":{shapes}}}"#);
            super::mark(&serde_json::from_str(&text).unwrap())
        };
        assert!(mark(r#"[{"path":"M0 0H10V10Z"},{"rect":[1,2,3,4,0.5],"turn":[-8,5,5]}]"#).is_some());
        for bad in [
            "[]",
            r#"["<script>"]"#,
            r#"[{"path":"M0 0\"/><script>"}]"#,
            r#"[{"path":"url(x)"}]"#,
            r#"[{"rect":[1,2,3]}]"#,
            r#"[{"rect":[1,2,-3,4,0]}]"#,
            r#"[{"rect":[1,2,3,4,1e9]}]"#,
            r#"[{"rect":[1,2,3,4,0],"turn":["x"]}]"#,
        ] {
            assert!(mark(bad).is_none(), "{bad}");
        }
        let outside = r#"{"place":[4,4,30,16],"view":[0,0,10,10],"shapes":[{"path":"M0 0"}]}"#;
        assert!(super::mark(&serde_json::from_str(outside).unwrap()).is_none());
    }
}
