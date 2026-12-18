use crate::{library::*, platform::*};
use anyhow::{ensure, Context, Result};
use serde_json::{json, Value};
use std::{
    collections::{HashMap, HashSet},
    fs,
    io::{BufRead, BufReader, Read},
    path::Path,
};

const FORMAT: &str = "progression-launcher-mod-list";
pub fn export(b: &Board, dialog: rfd::FileDialog) -> Result<Value> {
    let data = json!({"format":FORMAT,"version":1,"gameVersion":b.version,"exported":chrono::Local::now().to_rfc3339(),
        "mods":b.active.iter().map(|r|json!({"name":r.meta.name,"packageId":r.meta.package,"steamId":if valid_id(&r.meta.id){&r.meta.id}else{""}})).collect::<Vec<_>>()});
    let root = launcher_data().join("Mod lists");
    fs::create_dir_all(&root)?;
    if let Some(path) = dialog
        .set_directory(root)
        .set_file_name("Progression.json")
        .add_filter("Mod list", &["json"])
        .save_file()
    {
        ensure!(
            path.extension().is_some_and(|x| x == "json"),
            "Choose a .json file."
        );
        atomic(&path, &serde_json::to_vec_pretty(&data)?)?;
        Ok(json!(path))
    } else {
        Ok(Value::Null)
    }
}
fn header(path: &Path) -> Result<Value> {
    let reader = fs::File::open(path)?.take(8 * 1024 * 1024);
    if path
        .extension()
        .unwrap_or_default()
        .to_string_lossy()
        .eq_ignore_ascii_case("json")
    {
        let mut text = String::new();
        let mut file = reader;
        file.read_to_string(&mut text)?;
        let doc: Value = serde_json::from_str(text.trim_start_matches('\u{feff}'))?;
        ensure!(
            doc["format"] == FORMAT && doc["mods"].is_array(),
            "Choose a Progression mod list."
        );
        return Ok(doc);
    }
    let mut buf = BufReader::new(reader);
    let mut xml = vec![];
    while buf.read_until(b'>', &mut xml)? > 0 {
        if xml.ends_with(b"</meta>") {
            break;
        }
    }
    let s = std::str::from_utf8(&xml)?;
    let start = s
        .find("<meta>")
        .context("Save has no readable mod header.")?;
    let doc = roxmltree::Document::parse(&s[start..])?;
    let child = |tag: &str| doc.root_element().children().find(|n| n.has_tag_name(tag));
    let values = |tag: &str| {
        child(tag)
            .into_iter()
            .flat_map(|n| n.children())
            .filter(|n| n.has_tag_name("li"))
            .map(|n| n.text().unwrap_or("").trim())
            .collect::<Vec<_>>()
    };
    let packages = values("modIds");
    let ids = values("modSteamIds");
    let names = values("modNames");
    let mut mods = vec![];
    for (i, pkg) in packages.iter().enumerate() {
        let id = if ids.len() == packages.len() && valid_id(ids[i]) {
            ids[i]
        } else {
            ""
        };
        mods.push(json!({"packageId":pkg,"steamId":id,"name":if names.len()==packages.len(){names[i]}else{pkg}}));
    }
    Ok(json!({"mods":mods,"gameVersion":child("gameVersion").and_then(|n|n.text())}))
}
struct Index<'a> {
    board: &'a Board,
    by_package: HashMap<&'a str, &'a Row>,
    by_id: HashMap<&'a str, &'a Row>,
}

impl<'a> Index<'a> {
    fn new(board: &'a Board) -> Self {
        Self {
            board,
            by_package: board.iter().map(|r| (r.meta.package.as_str(), r)).collect(),
            by_id: board.iter().map(|r| (r.meta.id.as_str(), r)).collect(),
        }
    }

    // Save-picker badges only need a count. Build review rows on selection.
    fn plan(&self, data: &Value, summary: bool) -> Result<Value> {
        let mut desired = HashSet::new();
        let mut unknown = vec![];
        let mut absent = vec![];
        let mut packages = HashSet::new();
        let mut dlc = vec![];
        let mut skipped = vec![];
        for item in data["mods"].as_array().context("No mod list")? {
            let package = item["packageId"]
                .as_str()
                .unwrap_or("")
                .trim()
                .to_lowercase();
            let pkg = package.trim_end_matches("_steam");
            if pkg.is_empty() || !packages.insert(pkg.to_string()) || pkg == CORE {
                continue;
            }
            let id = item["steamId"].as_str().unwrap_or("");
            let label = item["name"]
                .as_str()
                .filter(|s| !s.is_empty())
                .unwrap_or(pkg);
            if DLC.contains(&pkg) {
                if !summary && !self.by_package.contains_key(pkg) {
                    dlc.push(format!("Save needs {pkg}"));
                }
                continue;
            }
            if let Some(&row) = self.by_package.get(pkg).or_else(|| self.by_id.get(id)) {
                if row.excluded {
                    if !summary {
                        skipped.push(label.to_owned());
                    }
                    continue;
                }
                desired.insert(row.meta.id.as_str());
                if summary {
                    continue;
                }
                if !row.installed && valid_id(&row.meta.id) {
                    absent.push(json!({"id":row.meta.id,"name":label}));
                }
            } else if summary {
                continue;
            } else if valid_id(id) {
                absent.push(json!({"id":id,"name":label}));
            } else {
                unknown.push(label.to_owned());
            }
        }
        ensure!(!packages.is_empty(), "This file does not list any mods.");
        let changes = self
            .board
            .iter()
            .filter(|r| r.meta.source != "Game" && !r.excluded)
            .filter(|r| desired.contains(r.meta.id.as_str()) != r.required);
        if summary {
            return Ok(json!({"count":changes.count(),"version":data["gameVersion"]}));
        }
        for pkg in DLC {
            if self.by_package.contains_key(pkg) && !packages.contains(pkg) {
                dlc.push(format!("Extra expansion {pkg}"));
            }
        }
        let changes: Vec<_> = changes
            .map(|row| {
                json!({
                    "id": row.meta.id, "name": row.meta.name, "on": !row.required,
                    "locked": matches!(row.mode.as_str(), "pinned" | "disabled")
                })
            })
            .collect();
        Ok(
            json!({"version":data["gameVersion"],"changes":changes,"unknown":unknown,"absent":absent,"dlc":dlc,"skipped":skipped}),
        )
    }
}
fn plan(b: &Board, data: &Value) -> Result<Value> {
    Index::new(b).plan(data, false)
}
pub fn saves(p: &Paths, b: &Board) -> Result<Value> {
    let index = Index::new(b);
    let dir = p
        .config_dir()?
        .parent()
        .context("No Saves directory")?
        .join("Saves");
    let mut items = vec![];
    if dir.is_dir() {
        for file in fs::read_dir(&dir)?.flatten() {
            let path = file.path();
            if !path.is_file()
                || !path
                    .extension()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .eq_ignore_ascii_case("rws")
            {
                continue;
            }
            let modified = file
                .metadata()?
                .modified()?
                .duration_since(std::time::UNIX_EPOCH)?
                .as_secs();
            let info = header(&path)
                .and_then(|d| index.plan(&d, true))
                .unwrap_or_else(|e| json!({"error":e.to_string()}));
            items.push(
                json!({"name":file.file_name().to_string_lossy(),"modified":modified,"info":info}),
            );
        }
    }
    items.sort_by_key(|i| std::cmp::Reverse(i["modified"].as_u64()));
    Ok(Value::Array(items))
}
pub fn import(
    p: &Paths,
    b: &Board,
    name: &str,
    export_file: bool,
    dialog: rfd::FileDialog,
) -> Result<Value> {
    let path = if name.is_empty() {
        let dialog = if export_file {
            dialog
                .set_title("Import list from export file")
                .add_filter("Progression mod lists", &["json"])
        } else {
            dialog
                .set_title("Import list from save")
                .add_filter("RimWorld saves", &["rws"])
        };
        let Some(file) = dialog.pick_file() else {
            return Ok(Value::Null);
        };
        file
    } else {
        ensure!(
            Path::new(name).file_name().is_some_and(|s| s == name)
                && name.to_lowercase().ends_with(".rws"),
            "Invalid save name."
        );
        p.config_dir()?
            .parent()
            .context("Missing save folder")?
            .join("Saves")
            .join(name)
    };
    plan(b, &header(&path)?)
}
#[test]
fn badges_count_the_same_rows_as_the_import_review() {
    let row = |id: &str, required, excluded| Row {
        meta: crate::Entry {
            id: id.into(),
            package: format!("pkg.{id}"),
            ..Default::default()
        },
        required,
        excluded,
        ..Default::default()
    };
    let board = Board {
        active: vec![row("11", true, false), row("12", true, false)],
        inactive: vec![row("13", false, false), row("14", false, true)],
        ..Default::default()
    };
    let data = json!({"gameVersion":"1.6","mods":[
        {"packageId":"PKG.11_steam"}, {"packageId":"renamed","steamId":"13"},
        {"packageId":"pkg.14"}, {"packageId":"unknown"}]});
    let index = Index::new(&board);
    let summary = index.plan(&data, true).unwrap();
    let review = index.plan(&data, false).unwrap();
    assert_eq!(summary, json!({"count":2, "version":"1.6"}));
    assert_eq!(review["changes"].as_array().unwrap().len(), 2);
    assert_eq!(review["changes"][0]["on"], false);
    assert_eq!(review["changes"][1]["on"], true);
}

#[test]
fn save_reads_header_only() {
    let f = tempfile::NamedTempFile::new().unwrap();
    fs::write(f.path(),"<savegame><meta><modIds><li>A_steam</li></modIds><modSteamIds><li>42</li></modSteamIds></meta><unreadable").unwrap();
    let data = header(f.path()).unwrap();
    let result = plan(&Board::default(), &data).unwrap();
    assert_eq!(result["absent"][0]["id"], "42");
}

#[test]
fn export_file_import_reads_progression_json() {
    let file = tempfile::Builder::new().suffix(".json").tempfile().unwrap();
    fs::write(file.path(),br#"{"format":"progression-launcher-mod-list","mods":[{"packageId":"test.mod","steamId":"42","name":"Test mod"}]}"#).unwrap();
    let data = header(file.path()).unwrap();
    let result = plan(&Board::default(), &data).unwrap();
    assert_eq!(result["absent"][0]["id"], "42");
}
