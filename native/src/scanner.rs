use serde::Serialize;
use std::{
    fs,
    io::Read,
    path::{Path, PathBuf},
};

#[derive(Clone, Default)]
struct Folders {
    local: Option<PathBuf>,
    workshop: Option<PathBuf>,
    sample: Option<usize>,
}

#[derive(Serialize, Debug, Clone, Default, PartialEq)]
struct Entry {
    id: String,
    name: String,
    package: String,
    author: String,
    #[serde(skip)]
    description: std::sync::Arc<str>,
    dependencies: Vec<String>,
    #[serde(skip_serializing_if = "library::Map::is_empty")]
    dependency_names: library::Map<String>,
    #[serde(skip)]
    after: Vec<String>,
    #[serde(skip)]
    before: Vec<String>,
    #[serde(skip)]
    path: PathBuf,
    #[serde(skip)]
    versions: Vec<(String, Dependencies)>,
    source: &'static str,
}

#[derive(Clone, Debug, Default, PartialEq)]
struct Dependencies {
    ids: Vec<String>,
    names: library::Map<String>,
}

fn dependencies(group: roxmltree::Node<'_, '_>) -> Dependencies {
    let mut result = Dependencies::default();
    for node in group
        .descendants()
        .filter(|n| n.tag_name().name().eq_ignore_ascii_case("packageId"))
    {
        let id = node.text().unwrap_or_default().trim().to_lowercase();
        if id.is_empty() {
            continue;
        }
        if let Some(name) = node
            .parent()
            .and_then(|parent| {
                parent
                    .children()
                    .find(|n| n.tag_name().name().eq_ignore_ascii_case("displayName"))
            })
            .and_then(|n| n.text())
            .map(str::trim)
            .filter(|s| !s.is_empty())
        {
            result.names.insert(id.clone(), name.to_string());
        }
        result.ids.push(id);
    }
    result
}

fn metadata(dir: &Path, source: &'static str) -> Option<Entry> {
    // Treat user-chosen directories as read-only. Bound each input even for a malformed file.
    fn read(path: &Path, limit: u64) -> Option<String> {
        let file = fs::File::open(path).ok()?;
        if !file.metadata().ok()?.is_file() {
            return None;
        }
        let mut xml = String::new();
        file.take(limit).read_to_string(&mut xml).ok()?;
        Some(xml)
    }
    let about = dir.join("About");
    let xml = read(&about.join("About.xml"), 4 * 1024 * 1024)?;
    let doc = roxmltree::Document::parse(&xml).ok()?;
    let root = doc.root_element();
    let child = |tag: &str| {
        root.children()
            .find(|n| n.tag_name().name().eq_ignore_ascii_case(tag))
    };
    let field = |tag: &str| {
        child(tag)
            .and_then(|n| n.text())
            .unwrap_or("")
            .trim()
            .to_string()
    };
    let list = |tag: &str, key: &str| {
        child(tag)
            .into_iter()
            .flat_map(|n| n.descendants())
            .filter(|n| n.has_tag_name(key))
            .filter_map(|n| n.text())
            .map(|s| s.trim().to_lowercase())
            .filter(|s| !s.is_empty())
            .collect::<Vec<_>>()
    };
    let mut id = dir.file_name()?.to_str()?.to_string();
    if !id.bytes().all(|b| b.is_ascii_digit()) {
        if let Some(published) = read(&about.join("PublishedFileId.txt"), 64) {
            let number = published.trim();
            if !number.is_empty() && number.bytes().all(|b| b.is_ascii_digit()) {
                id = number.to_string();
            }
        }
    }
    // Prevent a user folder named "game" from shadowing the base-game row.
    if !id.bytes().all(|b| b.is_ascii_digit()) {
        id = format!("folder:{id}");
    }
    let package = field("packageId").to_lowercase();
    if package.is_empty() {
        return None;
    }
    let mut author = field("author");
    if author.is_empty() {
        author = child("authors")
            .into_iter()
            .flat_map(|n| n.children())
            .filter(|n| n.has_tag_name("li"))
            .filter_map(|n| n.text())
            .map(str::trim)
            .collect::<Vec<_>>()
            .join(", ");
    }
    let deps = child("modDependencies")
        .map(dependencies)
        .unwrap_or_default();
    Some(Entry {
        id,
        package,
        source,
        author,
        name: field("name"),
        description: child("description")
            .and_then(|n| n.text())
            .unwrap_or_default()
            .trim()
            .chars()
            .take(1400)
            .collect::<String>()
            .into(),
        dependencies: deps.ids,
        dependency_names: deps.names,
        path: dir.to_path_buf(),
        versions: child("modDependenciesByVersion")
            .into_iter()
            .flat_map(|n| n.children())
            .filter(|n| n.is_element())
            .map(|n| (n.tag_name().name().to_string(), dependencies(n)))
            .collect(),
        after: list("loadAfter", "li"),
        before: list("loadBefore", "li"),
    })
}

#[derive(Serialize)]
struct Library {
    entries: Vec<Entry>,
    skipped: usize,
    local: Option<PathBuf>,
    workshop: Option<PathBuf>,
    sample: Option<usize>,
}

fn scan(folders: Folders) -> Result<Library, String> {
    let mut dirs = vec![];
    let mut skipped = 0;
    for (root, source) in [(&folders.local, "Local"), (&folders.workshop, "Workshop")] {
        if let Some(root) = root {
            for item in
                fs::read_dir(root).map_err(|e| format!("Cannot read {}. {e}", root.display()))?
            {
                match item {
                    Ok(file) if file.file_type().is_ok_and(|t| t.is_dir() || t.is_symlink()) => {
                        if !file.file_name().to_string_lossy().starts_with('.')
                            && (source == "Local"
                                || file
                                    .file_name()
                                    .to_string_lossy()
                                    .bytes()
                                    .all(|b| b.is_ascii_digit()))
                        {
                            dirs.push((file.path(), source))
                        }
                    }
                    Err(_) => skipped += 1,
                    _ => {}
                }
            }
        }
    }
    dirs.sort_unstable();
    let mut entries = Vec::new();
    let workers = std::thread::available_parallelism().map_or(2, |n| n.get().min(8));
    std::thread::scope(|scope| {
        let jobs: Vec<_> = dirs
            .chunks(dirs.len().div_ceil(workers).max(1))
            .map(|chunk| {
                scope.spawn(move || {
                    chunk
                        .iter()
                        .filter_map(|(p, s)| metadata(p, s))
                        .collect::<Vec<_>>()
                })
            })
            .collect();
        for job in jobs {
            entries.extend(job.join().expect("scan worker"));
        }
    });
    skipped += dirs.len() - entries.len();
    Ok(Library {
        entries,
        skipped,
        local: folders.local,
        workshop: folders.workshop,
        sample: folders.sample,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_and_workshop_copies_are_distinct() {
        let root = std::env::temp_dir().join(format!(
            "progression-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let local = root.join("Mods");
        let workshop = root.join("Workshop");
        for dir in [local.join("Named"), workshop.join("101")] {
            let about = dir.join("About");
            fs::create_dir_all(&about).unwrap();
            fs::write(about.join("PublishedFileId.txt"), "101\n").unwrap();
            fs::write(about.join("About.xml"), "<ModMetaData><name>A &amp; B</name><packageId>Test.Main</packageId><modDependencies><li><packageId>Test.Dep</packageId><displayName>Sample &amp; Co</displayName></li></modDependencies><loadBefore><li>Test.Other</li></loadBefore></ModMetaData>").unwrap();
        }
        fs::create_dir_all(local.join("bad/About")).unwrap();
        fs::write(local.join("bad/About/About.xml"), "<broken").unwrap();
        let library = scan(Folders {
            local: Some(local),
            workshop: Some(workshop),
            sample: None,
        })
        .unwrap();
        fs::remove_dir_all(root).unwrap();
        assert_eq!(library.skipped, 1);
        assert_eq!(library.entries.len(), 2);
        assert_ne!(library.entries[0].source, library.entries[1].source);
        for entry in library.entries {
            assert_eq!(entry.id, "101");
            assert_eq!(entry.package, "test.main");
            assert_eq!(entry.name, "A & B");
            assert_eq!(entry.dependencies, ["test.dep"]);
            assert_eq!(entry.dependency_names["test.dep"], "Sample & Co");
            assert_eq!(entry.before, ["test.other"]);
        }
    }
}
