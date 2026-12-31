//! Minimal D-Bus bridge for COSMIC applications running outside a COSMIC session.
//!
//! Provides two session bus services:
//! 1. `com.system76.CosmicSettingsDaemon`: WatchConfig/WatchState + Changed signal
//!    backed by inotify so COSMIC apps reload themes and fonts live.
//! 2. `org.freedesktop.FileManager1`: routes "Show in folder" calls to cosmic-files.

use futures_util::StreamExt;
use inotify::{Inotify, WatchDescriptor, WatchMask, Watches};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use zbus::names::OwnedWellKnownName;
use zbus::object_server::{ObjectServer, SignalEmitter};
use zbus::zvariant::OwnedObjectPath;
use zbus::{fdo, interface};

const NAME: &str = "com.system76.CosmicSettingsDaemon";
const PATH: &str = "/com/system76/CosmicSettingsDaemon";
const CONFIG_IFACE: &str = "com.system76.CosmicSettingsDaemon.Config";
const FM_NAME: &str = "org.freedesktop.FileManager1";
const FM_PATH: &str = "/org/freedesktop/FileManager1";

#[derive(Default)]
struct Registry {
    paths: HashMap<(bool, String, u64), OwnedObjectPath>,
    watched: HashMap<WatchDescriptor, (String, OwnedObjectPath)>,
}

struct Daemon {
    watches: Mutex<Watches>,
    reg: Arc<Mutex<Registry>>,
}

impl Daemon {
    async fn watch(
        &self,
        server: &ObjectServer,
        is_state: bool,
        id: String,
        version: u64,
    ) -> fdo::Result<(OwnedObjectPath, OwnedWellKnownName)> {
        let name = OwnedWellKnownName::try_from(NAME).map_err(|e| fdo::Error::Failed(e.to_string()))?;
        if id.is_empty() || id.contains('/') || id.starts_with('.') {
            return Err(fdo::Error::InvalidArgs(format!("invalid id: {id}")));
        }
        let key = (is_state, id.clone(), version);
        if let Some(p) = self.reg.lock().unwrap().paths.get(&key) {
            return Ok((p.clone(), name));
        }

        let home = PathBuf::from(std::env::var_os("HOME").unwrap_or_default());
        let base = if is_state {
            std::env::var_os("XDG_STATE_HOME").map(PathBuf::from).unwrap_or(home.join(".local/state"))
        } else {
            std::env::var_os("XDG_CONFIG_HOME").map(PathBuf::from).unwrap_or(home.join(".config"))
        };
        let dir = base.join("cosmic").join(&id).join(format!("v{version}"));
        std::fs::create_dir_all(&dir).map_err(|e| fdo::Error::Failed(e.to_string()))?;

        let n = self.reg.lock().unwrap().paths.len();
        let path = OwnedObjectPath::try_from(format!("{PATH}/{}/{n}", if is_state { "State" } else { "Config" }))
            .map_err(|e| fdo::Error::Failed(e.to_string()))?;
        server.at(&path, ConfigObject).await.map_err(|e| fdo::Error::Failed(e.to_string()))?;

        let wd = self
            .watches
            .lock()
            .unwrap()
            .add(&dir, WatchMask::MOVED_TO | WatchMask::CLOSE_WRITE | WatchMask::DELETE)
            .map_err(|e| fdo::Error::Failed(e.to_string()))?;
        let mut reg = self.reg.lock().unwrap();
        reg.watched.insert(wd, (id, path.clone()));
        reg.paths.insert(key, path.clone());
        Ok((path, name))
    }
}

#[interface(name = "com.system76.CosmicSettingsDaemon")]
impl Daemon {
    async fn watch_config(
        &self,
        #[zbus(object_server)] server: &ObjectServer,
        id: String,
        version: u64,
    ) -> fdo::Result<(OwnedObjectPath, OwnedWellKnownName)> {
        self.watch(server, false, id, version).await
    }

    async fn watch_state(
        &self,
        #[zbus(object_server)] server: &ObjectServer,
        id: String,
        version: u64,
    ) -> fdo::Result<(OwnedObjectPath, OwnedWellKnownName)> {
        self.watch(server, true, id, version).await
    }
}

struct ConfigObject;

#[interface(name = "com.system76.CosmicSettingsDaemon.Config")]
impl ConfigObject {
    #[zbus(signal)]
    async fn changed(emitter: &SignalEmitter<'_>, id: String, key: String) -> zbus::Result<()>;
}

struct FileManager;

impl FileManager {
    fn open(uris: Vec<String>, startup_id: String) {
        let mut cmd = std::process::Command::new("cosmic-files");
        cmd.args(uris);
        if !startup_id.is_empty() {
            cmd.env("XDG_ACTIVATION_TOKEN", startup_id);
        }
        match cmd.spawn() {
            Ok(mut child) => {
                std::thread::spawn(move || child.wait());
            }
            Err(e) => eprintln!("cosmic-bridge: failed to launch cosmic-files: {e}"),
        }
    }
}

#[interface(name = "org.freedesktop.FileManager1")]
impl FileManager {
    fn show_folders(&self, uris: Vec<String>, startup_id: String) {
        Self::open(uris, startup_id)
    }
    fn show_items(&self, uris: Vec<String>, startup_id: String) {
        Self::open(uris, startup_id)
    }
    fn show_item_properties(&self, uris: Vec<String>, startup_id: String) {
        Self::open(uris, startup_id)
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let inotify = Inotify::init()?;
    let reg = Arc::new(Mutex::new(Registry::default()));
    let daemon = Daemon {
        watches: Mutex::new(inotify.watches()),
        reg: reg.clone(),
    };

    let conn = zbus::connection::Builder::session()?
        .name(NAME)?
        .serve_at(PATH, daemon)?
        .serve_at(FM_PATH, FileManager)?
        .build()
        .await?;
    if let Err(e) = conn.request_name(FM_NAME).await {
        eprintln!("cosmic-bridge: {FM_NAME} unavailable: {e}");
    }

    let mut events = inotify.into_event_stream([0u8; 8192])?;
    while let Some(ev) = events.next().await {
        let ev = ev?;
        let Some(key) = ev.name.as_deref().and_then(|n| n.to_str()) else {
            continue;
        };
        if key.starts_with('.') {
            continue;
        }
        let target = reg.lock().unwrap().watched.get(&ev.wd).cloned();
        let Some((id, path)) = target else {
            continue;
        };
        let _ = conn.emit_signal(None::<()>, &path, CONFIG_IFACE, "Changed", &(id.as_str(), key)).await;
    }
    Ok(())
}
