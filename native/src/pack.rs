use crate::platform::valid_id;
use anyhow::{ensure, Context, Result};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::{HashMap, HashSet},
    time::Duration,
};

#[derive(Clone, Debug, Serialize, Deserialize, Default, PartialEq)]
#[serde(default)]
pub struct Item {
    #[serde(rename = "item_id")]
    pub id: String,
    pub title: String,
    pub collection: String,
    pub deleted: bool,
    #[serde(skip)]
    pub homebrew: bool,
}
#[derive(Clone, Serialize, Deserialize, Debug, PartialEq)]
pub struct Pack {
    #[serde(alias = "collection_id")]
    pub id: String,
    pub title: String,
    pub mode: String,
    pub enabled: bool,
    pub items: Vec<Item>,
}
#[derive(Clone, Default, Serialize, Deserialize, Debug, PartialEq)]
pub struct Catalog {
    pub items: Vec<Item>,
    #[serde(default)]
    pub home: Vec<Pack>,
}
impl Catalog {
    pub fn composed(&self) -> Vec<Item> {
        let mut seen = HashSet::new();
        let enabled: Vec<_> = self.home.iter().filter(|p| p.enabled).collect();
        let mut rows: Vec<_> = if enabled.iter().any(|p| p.mode == "replace") {
            vec![]
        } else {
            self.items.clone()
        };
        for mode in ["replace", "add"] {
            for p in enabled.iter().filter(|p| p.mode == mode) {
                for item in &p.items {
                    rows.push(Item {
                        collection: p.title.clone(),
                        homebrew: true,
                        ..item.clone()
                    });
                }
            }
        }
        for p in enabled.iter().filter(|p| p.mode == "remove") {
            seen.extend(p.items.iter().filter(|m| !m.deleted).map(|m| m.id.clone()));
        }
        rows.retain(|m| seen.insert(m.id.clone()));
        rows
    }
    pub fn fresh(&self) -> Result<Self> {
        // Progression collections cross-link each other. Only direct Workshop
        // items belong to each category. Homebrew can include subcollections.
        let groups = [
            ("Core", "3521297585"),
            ("Content", "3521319712"),
            ("Cosmetics", "3637541646"),
        ];
        let parts = std::thread::scope(|scope| {
            let checks = groups.map(|(title, id)| {
                scope.spawn(move || {
                    let old: Vec<_> = self
                        .items
                        .iter()
                        .filter(|m| m.collection == title)
                        .cloned()
                        .collect();
                    collection(id, title, &old, false)
                })
            });
            checks
                .into_iter()
                .map(|check| {
                    check
                        .join()
                        .map_err(|_| anyhow::anyhow!("Steam collection check interrupted."))?
                })
                .collect::<Result<Vec<_>>>()
        })?;
        let mut items: Vec<Item> = parts.into_iter().flatten().collect();
        let mut seen = HashSet::new();
        items.retain(|m| seen.insert(m.id.clone()));
        let mut home = self.home.clone();
        for p in home.iter_mut().filter(|p| p.enabled) {
            p.items = collection(&p.id, &p.title, &p.items, true)?;
        }
        Ok(Self { items, home })
    }
    pub fn diff(&self, other: &Catalog) -> Value {
        let a = self.composed();
        let b = other.composed();
        let delta = |x: &[Item], y: &[Item]| {
            let known: HashSet<_> = y.iter().filter(|i| !i.deleted).map(|i| &i.id).collect();
            x.iter()
                .filter(|i| !i.deleted && !known.contains(&i.id))
                .cloned()
                .collect::<Vec<_>>()
        };
        let added = delta(&b, &a);
        let removed = delta(&a, &b);
        let old_base: HashSet<_> = self
            .items
            .iter()
            .filter(|i| !i.deleted)
            .map(|i| &i.id)
            .collect();
        let new_base: HashSet<_> = other
            .items
            .iter()
            .filter(|i| !i.deleted)
            .map(|i| &i.id)
            .collect();
        let home_only = added
            .iter()
            .chain(&removed)
            .all(|i| old_base.contains(&i.id) == new_base.contains(&i.id));
        json!({"added":added,"removed":removed,"homeOnly":home_only})
    }
}
pub fn http() -> Result<reqwest::blocking::Client> {
    Ok(reqwest::blocking::Client::builder()
        .user_agent(concat!("ProgressionLauncher/", env!("CARGO_PKG_VERSION")))
        .https_only(true)
        .connect_timeout(Duration::from_secs(8))
        .timeout(Duration::from_secs(25))
        .build()?)
}
fn post(
    client: &reqwest::blocking::Client,
    method: &str,
    param: &str,
    ids: &[String],
) -> Result<Value> {
    let mut pairs = vec![(param.to_string(), ids.len().to_string())];
    for (i, id) in ids.iter().enumerate() {
        ensure!(valid_id(id), "Expected a numeric Workshop ID.");
        pairs.push((format!("publishedfileids[{i}]"), id.clone()));
    }
    let mut value: Value = client
        .post(format!(
            "https://api.steampowered.com/ISteamRemoteStorage/{method}/v1/"
        ))
        .form(&pairs)
        .send()?
        .error_for_status()?
        .json()?;
    value
        .get_mut("response")
        .map(Value::take)
        .context("Steam omitted its response.")
}
pub fn number(v: &Value) -> u64 {
    v.as_u64()
        .or_else(|| v.as_str()?.parse().ok())
        .unwrap_or_default()
}
pub fn details(ids: &[String]) -> Result<HashMap<String, Value>> {
    let mut out = HashMap::new();
    if ids.is_empty() {
        return Ok(out);
    }
    let client = http()?;
    for size in [100, 25, 5] {
        let todo: Vec<_> = ids
            .iter()
            .filter(|id| !out.contains_key(*id))
            .cloned()
            .collect();
        for chunk in todo.chunks(size) {
            let v = post(&client, "GetPublishedFileDetails", "itemcount", chunk)?;
            for row in v["publishedfiledetails"]
                .as_array()
                .context("Steam omitted file details.")?
            {
                let id = number(&row["publishedfileid"]).to_string();
                if chunk.contains(&id) && matches!(number(&row["result"]), 1 | 9) {
                    ensure!(
                        number(&row["result"]) == 9 || number(&row["consumer_app_id"]) == 294100,
                        "Workshop item {id} is not for RimWorld."
                    );
                    // Descriptions, tags and screenshots can dwarf the four fields used here.
                    out.insert(
                        id,
                        json!({"title":row["title"], "result":row["result"],
                        "time_updated":row["time_updated"], "file_size":row["file_size"]}),
                    );
                }
            }
        }
    }
    ensure!(
        ids.iter().all(|k| out.contains_key(k)),
        "Steam returned partial metadata. Keeping your previous list."
    );
    Ok(out)
}
fn members(id: &str, nested: bool) -> Result<Vec<String>> {
    let mut ids = children(id, nested)?;
    let mut seen = HashSet::new();
    ids.retain(|id| seen.insert(id.clone()));
    Ok(ids)
}
fn children(id: &str, nested: bool) -> Result<Vec<String>> {
    let v = post(
        &http()?,
        "GetCollectionDetails",
        "collectioncount",
        &[id.to_owned()],
    )?;
    let group = &v["collectiondetails"][0];
    ensure!(
        number(&group["result"]) == 1,
        "Steam could not read collection {id}."
    );
    child_ids(group, nested)
}
fn child_ids(group: &Value, nested: bool) -> Result<Vec<String>> {
    let mut ids: Vec<_> = group["children"]
        .as_array()
        .context("Missing collection contents.")?
        .iter()
        .filter(|c| number(&c["filetype"]) == 0)
        .map(|c| number(&c["publishedfileid"]).to_string())
        .collect();
    if nested {
        for child in group["children"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|c| number(&c["filetype"]) == 2)
        {
            ids.extend(children(
                &number(&child["publishedfileid"]).to_string(),
                false,
            )?);
        }
    }
    ensure!(
        !ids.is_empty() && ids.iter().all(|i| valid_id(i)),
        "Steam returned an empty or damaged collection."
    );
    Ok(ids)
}
fn collection(id: &str, name: &str, old: &[Item], nested: bool) -> Result<Vec<Item>> {
    let mut ids = members(id, nested)?;
    let removed = |ids: &[String]| {
        let members: HashSet<_> = ids.iter().collect();
        old.iter()
            .filter(|m| !members.contains(&m.id))
            .map(|m| m.id.clone())
            .collect::<HashSet<_>>()
    };
    let missing = removed(&ids);
    if missing.len() >= 2 {
        ids = members(id, nested)?;
        let confirmed = removed(&ids);
        ensure!(
            confirmed.is_empty() || missing == confirmed,
            "Steam returned inconsistent removals for {name}. No changes applied."
        );
    }
    let known: HashMap<_, _> = old.iter().map(|m| (&m.id, m)).collect();
    let needed: Vec<_> = ids
        .iter()
        .filter(|id| {
            known
                .get(*id)
                .is_none_or(|m| m.deleted || m.title.is_empty())
        })
        .cloned()
        .collect();
    let titles = details(&needed)?;
    Ok(ids
        .into_iter()
        .map(|id| {
            if let Some(t) = titles.get(&id) {
                Item {
                    id,
                    title: t["title"].as_str().unwrap_or_default().to_owned(),
                    collection: name.into(),
                    deleted: number(&t["result"]) == 9,
                    ..Default::default()
                }
            } else {
                known[&id].clone()
            }
        })
        .collect())
}
pub fn link(text: &str, mode: &str) -> Result<Pack> {
    ensure!(
        matches!(mode, "replace" | "add" | "remove"),
        "Choose a Homebrew operation."
    );
    let re = regex::Regex::new(r"(?:^|[?&]id=)([0-9]+)(?:&|$)")?;
    let id = re
        .captures(text.trim())
        .context("Paste a Steam collection URL or ID.")?[1]
        .to_owned();
    #[cfg(feature = "benchmark")]
    if let Some(root) = crate::platform::fixture() {
        let path = root.join(format!("collection-{id}.json"));
        let items = serde_json::from_slice(&std::fs::read(path)?)?;
        return Ok(Pack {
            title: format!("Collection {id}"),
            id,
            items,
            mode: mode.into(),
            enabled: true,
        });
    }
    let info = details(std::slice::from_ref(&id))?;
    let title = info[&id]["title"]
        .as_str()
        .context("Collection not available.")?
        .to_owned();
    let items = collection(&id, &title, &[], true)?;
    Ok(Pack {
        id,
        title,
        items,
        mode: mode.into(),
        enabled: true,
    })
}
#[test]
fn progression_ignores_cross_links_and_rejects_empty_groups() {
    let group = json!({"children":[{"filetype":0,"publishedfileid":"102"},{"filetype":2,"publishedfileid":"222"}]});
    assert_eq!(child_ids(&group, false).unwrap(), ["102"]);
    assert!(child_ids(
        &json!({"children":[{"filetype":2,"publishedfileid":"222"}]}),
        false
    )
    .is_err());
}

pub fn update() -> Result<Value> {
    let releases: Vec<Value> = http()?
        .get("https://api.github.com/repos/Cody-Spring/ProgressionLauncher/releases?per_page=50")
        .send()?
        .error_for_status()?
        .json()?;
    Ok(select_update(&releases, &version_tag()))
}

pub fn version_tag() -> String {
    format!("v{}", env!("CARGO_PKG_VERSION").replace("-rc.", "RC"))
}

// Final releases sort above every numbered candidate for the same base version.
#[derive(PartialEq, Eq, PartialOrd, Ord)]
struct ReleaseVersion([u32; 3], bool, u32);

fn release_version(tag: &str) -> Option<ReleaseVersion> {
    let tag = tag.strip_prefix('v')?;
    let (base, candidate) = match tag.split_once("RC") {
        Some((base, rc)) => (base, Some(rc)),
        None => (tag, None),
    };
    let number = |s: &str| {
        let n = s.parse::<u32>().ok()?;
        (n.to_string() == s).then_some(n)
    };
    let mut parts = base.split('.');
    let version = [
        number(parts.next()?)?,
        number(parts.next()?)?,
        number(parts.next()?)?,
    ];
    if parts.next().is_some() || version[0] < 2 {
        return None;
    }
    let rc = match candidate {
        Some(s) => number(s).filter(|&n| n > 0)?,
        None => 0,
    };
    Some(ReleaseVersion(version, candidate.is_none(), rc))
}

fn select_update(releases: &[Value], current: &str) -> Value {
    let Some(mut newest) = release_version(current) else {
        return Value::Null;
    };
    let target = asset();
    let mut update = Value::Null;
    for release in releases {
        let tag = release["tag_name"].as_str().unwrap_or("");
        let Some(version) = release_version(tag) else {
            continue;
        };
        if release["draft"] == true
            || version <= newest
            || (version.1 && release["prerelease"] == true)
        {
            continue;
        }
        if let Some(assets) = release["assets"].as_array() {
            let uploaded = |name: &str| {
                assets
                    .iter()
                    .any(|a| a["name"] == name && a["state"] == "uploaded")
            };
            if uploaded(&target) {
                newest = version;
                update = json!({"tag":tag,"asset":target,"checksummed":uploaded(&format!("{target}.sha256"))});
            }
        }
    }
    update
}

#[test]
fn updates_follow_numbered_candidates_then_stable_releases() {
    let release = |tag: &str| {
        json!({"tag_name":tag,"prerelease":tag.contains("RC"),
        "assets":[{"name":asset(),"state":"uploaded"},{"name":format!("{}.sha256",asset()),"state":"uploaded"}]})
    };
    let current = "v2.0.0RC1";
    let mut releases = vec![
        release("v1.99.0"),
        release(current),
        release("v2.0.1-test"),
        release("v2.0.0RC0"),
    ];
    assert!(select_update(&releases, current).is_null());
    releases.push(release("v2.0.0RC2"));
    assert_eq!(select_update(&releases, current)["tag"], "v2.0.0RC2");
    releases.push(release("v2.0.0RC10"));
    assert_eq!(select_update(&releases, current)["tag"], "v2.0.0RC10");
    releases.push(release("v2.0.0"));
    assert_eq!(select_update(&releases, current)["tag"], "v2.0.0");
    releases.insert(0, release("v2.0.1"));
    let mut draft = release("v3.0.0");
    draft["draft"] = json!(true);
    releases.push(draft);
    releases.push(json!({"tag_name":"v2.1.0","assets":[{"name":"other","state":"uploaded"}]}));
    let update = select_update(&releases, current);
    assert_eq!(update["tag"], "v2.0.1");
    assert_eq!(update["checksummed"], true);
    assert!(select_update(&releases, "v2.0.1").is_null());
}
pub fn asset() -> String {
    let (platform, arch) = match std::env::consts::OS {
        "windows" => return "ProgressionLauncher-v2.exe".into(),
        "macos" => (
            "macOS",
            if cfg!(target_arch = "aarch64") {
                "arm64"
            } else {
                "x86_64"
            },
        ),
        _ => ("Linux", "x86_64"),
    };
    format!("ProgressionLauncher-v2-{platform}-{arch}.zip")
}
