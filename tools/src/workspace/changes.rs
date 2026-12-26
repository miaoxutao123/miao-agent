//! Snapshot complete UTF-8 images before the first write. Never touch the Git index.
use super::*;
use serde::Serialize;
use std::collections::HashSet;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Edit {
    path: String,
    expected_sha256: String,
    old: String,
    new: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Batch {
    edits: Vec<Edit>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Create {
    path: String,
    content: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Rollback {
    change_id: String,
}

#[derive(Serialize, Deserialize)]
struct Manifest {
    root: PathBuf,
    files: Vec<Change>,
}

#[derive(Serialize, Deserialize)]
struct Change {
    path: String,
    before: Option<String>,
    before_sha256: Option<String>,
    after: String,
    sha256: String,
}

fn patch(data: &str, mut old: String, mut new: String) -> ToolResult<String> {
    // Only adapt LF-only hunks for uniformly CRLF files. Hash the original bytes.
    if old.contains('\n')
        && !old.contains('\r')
        && data.contains("\r\n")
        && data
            .split_inclusive('\n')
            .all(|l| !l.ends_with('\n') || l.ends_with("\r\n"))
    {
        old = old.replace('\n', "\r\n");
        if !new.contains('\r') {
            new = new.replace('\n', "\r\n");
        }
    }
    // matches() skips overlapping occurrences such as "aa" in "aaa".
    let first = data.find(&old);
    if old.is_empty() || first.is_none() || first != data.rfind(&old) {
        return Err("ambiguous_edit");
    }
    Ok(data.replacen(&old, &new, 1))
}

impl Workspace {
    fn change_dir(&self, id: &str) -> ToolResult<PathBuf> {
        if !safe_component(id)
            || id.len() > 128
            || !id
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
        {
            return Err("bad_change_id");
        }
        if let Some(dir) = self.settings.get().and_then(|s| s.changes_dir.as_ref()) {
            if dir.canonicalize().as_ref().ok() != Some(dir) {
                return Err("bad_changes_dir");
            }
            return Ok(dir.join(id));
        }
        // Direct RPC clients can opt out of persistence, as with temporary job logs.
        if self.temp.get().is_none() {
            let dir = tempfile::tempdir().map_err(|_| "change_storage_failed")?;
            if dir
                .path()
                .canonicalize()
                .map_err(|_| "change_storage_failed")?
                .starts_with(&self.root)
            {
                return Err("bad_changes_dir");
            }
            self.temp.set(dir).unwrap();
        }
        Ok(self.temp.get().unwrap().path().join(id))
    }

    fn prepare_edit(&self, edit: Edit) -> ToolResult<Change> {
        let Edit {
            path,
            old,
            new,
            expected_sha256,
        } = edit;
        let create = expected_sha256 == "new";
        let target = self.resolve(&path, create)?;
        let (before, before_sha256, after) = if create {
            if !old.is_empty() {
                return Err("bad_arguments");
            }
            (None, None, new)
        } else {
            let data = load(&target)?;
            if digest(&data) != expected_sha256 {
                return Err("conflict");
            }
            let after = patch(&data, old, new)?;
            (Some(data), Some(expected_sha256), after)
        };
        if after.len() > MAX || after.contains('\0') {
            return Err("bad_content");
        }
        Ok(Change {
            path,
            before,
            before_sha256,
            sha256: digest(&after),
            after,
        })
    }

    fn write_change(&self, file: &Change, reverse: bool) -> ToolResult<()> {
        let target = self.resolve(&file.path, !reverse && file.before.is_none())?;
        if !reverse {
            return self.save(&target, &file.after, file.before_sha256.as_deref());
        }
        if let Some(original) = &file.before {
            return self.save(&target, original, Some(&file.sha256));
        }
        if digest(&load(&target)?) != file.sha256 {
            return Err("conflict");
        }
        fs::remove_file(target).map_err(|_| "remove_failed")
    }

    fn apply_batch(
        &self,
        files: &[Change],
        reverse: bool,
        marker: &Path,
        op: &str,
    ) -> ToolResult<()> {
        let mut applied = 0;
        let result = (|| {
            for file in files {
                self.write_change(file, reverse)?;
                applied += 1;
            }
            let mut mark = NamedTempFile::new_in(marker.parent().unwrap())
                .map_err(|_| "change_storage_failed")?;
            mark.write_all(op.as_bytes())
                .map_err(|_| "change_storage_failed")?;
            mark.persist_noclobber(marker)
                .map_err(|_| "change_storage_failed")?;
            Ok(())
        })();
        if let Err(error) = result {
            // Recheck hashes during compensation too. Another writer may have intervened.
            let mut failure = error;
            for file in files[..applied].iter().rev() {
                if self.write_change(file, !reverse).is_err() {
                    failure = "compensation_failed";
                }
            }
            return Err(failure);
        }
        Ok(())
    }

    pub(super) fn edit(&self, op: &str, name: &str, args: Value) -> ToolResult<Value> {
        let edits = match name {
            "write_file" => {
                let Create { path, content } =
                    serde_json::from_value(args).map_err(|_| "bad_arguments")?;
                vec![Edit {
                    path,
                    old: String::new(),
                    new: content,
                    expected_sha256: "new".into(),
                }]
            }
            "apply_patch" => {
                let edit: Edit = serde_json::from_value(args).map_err(|_| "bad_arguments")?;
                if edit.expected_sha256 == "new" {
                    return Err("bad_arguments");
                }
                vec![edit]
            }
            _ => {
                serde_json::from_value::<Batch>(args)
                    .map_err(|_| "bad_arguments")?
                    .edits
            }
        };
        if !(1..=16).contains(&edits.len()) {
            return Err("bad_arguments");
        }
        let dir = self.change_dir(op)?;
        let mut seen = HashSet::new();
        let mut files = Vec::new();
        for edit in edits {
            let key = if cfg!(windows) {
                edit.path.to_lowercase()
            } else {
                edit.path.clone()
            };
            if !seen.insert(key) {
                return Err("duplicate_path");
            }
            files.push(self.prepare_edit(edit)?);
        }
        let manifest = Manifest {
            root: self.root.clone(),
            files,
        };
        fs::create_dir(&dir).map_err(|e| {
            if e.kind() == io::ErrorKind::AlreadyExists {
                "change_exists"
            } else {
                "change_storage_failed"
            }
        })?;
        let out =
            fs::File::create_new(dir.join("manifest.json")).map_err(|_| "change_storage_failed")?;
        let mut out = io::BufWriter::new(out);
        serde_json::to_writer(&mut out, &manifest).map_err(|_| "change_storage_failed")?;
        out.flush()
            .and_then(|_| out.get_ref().sync_all())
            .map_err(|_| "change_storage_failed")?;
        self.apply_batch(&manifest.files, false, &dir.join("applied"), op)?;

        let files: Vec<Value> = manifest.files.iter().map(|f| json!({
            "path":f.path,"before_sha256":f.before_sha256,"sha256":f.sha256,"bytes":f.after.len()
        })).collect();
        let mut receipt = json!({"change_id":op, "files":files});
        if name != "edit_files" {
            receipt["sha256"] = files[0]["sha256"].clone();
            receipt["bytes"] = files[0]["bytes"].clone();
        }
        Ok(receipt)
    }

    pub(super) fn rollback(&self, op: &str, args: Value) -> ToolResult<Value> {
        let Rollback { change_id } = serde_json::from_value(args).map_err(|_| "bad_arguments")?;
        let dir = self.change_dir(&change_id)?;
        if !fs::symlink_metadata(&dir).is_ok_and(|m| m.is_dir() && !linked(&m))
            || load(&dir.join("applied")).as_deref() != Ok(&change_id)
        {
            return Err("change_not_found");
        }
        let marker = dir.join("rolled_back");
        if marker.exists() {
            return Err("already_rolled_back");
        }
        let input =
            open_regular(&dir.join("manifest.json")).map_err(|_| "change_storage_failed")?;
        let manifest: Manifest =
            serde_json::from_reader(io::BufReader::new(input)).map_err(|_| "invalid_change")?;
        if manifest.root != self.root {
            return Err("wrong_workspace");
        }
        let mut files = Vec::new();
        for file in &manifest.files {
            if file.before.as_deref().map(digest) != file.before_sha256
                || digest(&file.after) != file.sha256
            {
                return Err("invalid_change");
            }
            let current = self.resolve(&file.path, false).and_then(|p| load(&p));
            if current.as_deref() != Ok(&file.after) {
                return Err("conflict");
            }
            files.push(json!({"path":file.path,"sha256":file.before_sha256,
                              "bytes":file.before.as_ref().map_or(0, String::len)}));
        }
        self.apply_batch(&manifest.files, true, &marker, op)?;
        Ok(json!({"change_id":change_id, "rolled_back":true, "files":files}))
    }
}

#[test]
fn mid_batch_conflict_undoes_only_preceding_writes() {
    let root = tempfile::tempdir().unwrap();
    let ws = Workspace::new(root.path().to_owned(), std::env::current_exe().unwrap()).unwrap();
    let file = root.path().join("existing");
    fs::write(&file, "original").unwrap();
    let prepared = [
        ws.prepare_edit(Edit {
            path: "created".into(),
            expected_sha256: "new".into(),
            old: String::new(),
            new: "x".into(),
        })
        .unwrap(),
        ws.prepare_edit(Edit {
            path: "existing".into(),
            expected_sha256: digest("original"),
            old: "original".into(),
            new: "y".into(),
        })
        .unwrap(),
    ];
    fs::write(&file, "user edit").unwrap();
    assert_eq!(
        ws.apply_batch(&prepared, false, &root.path().join("commit"), "op"),
        Err("conflict")
    );
    assert!(!root.path().join("created").exists());
    assert_eq!(fs::read_to_string(file).unwrap(), "user edit");
}
