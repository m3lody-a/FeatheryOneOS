//! Converts the active Caelestia palette (~/.local/state/caelestia/scheme.json)
//! into COSMIC application themes (COSMIC Files and the COSMIC portal dialog).
//!
//! Uses libcosmic's ThemeBuilder so derived colors (hover, pressed, dividers,
//! and foreground text) match native COSMIC rendering. Writes only when values
//! change so running apps reload via cosmic-bridge without redundant churn.

use cosmic_config::{Config, ConfigGet, ConfigSet, CosmicConfigEntry};
use cosmic_theme::palette::{Srgb, Srgba};
use cosmic_theme::{Theme, ThemeBuilder, ThemeMode};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use std::path::PathBuf;
use std::process::ExitCode;

fn hex(colours: &serde_json::Value, key: &str) -> Result<Srgb<u8>, String> {
    let s = colours
        .get(key)
        .and_then(|v| v.as_str())
        .ok_or_else(|| format!("scheme.json missing color '{key}'"))?;
    let s = s.trim_start_matches('#');
    let v = u32::from_str_radix(s.get(..6).unwrap_or(""), 16)
        .map_err(|_| format!("invalid hex color in '{key}': {s}"))?;
    Ok(Srgb::new((v >> 16) as u8, (v >> 8) as u8, v as u8))
}

fn rgb(c: Srgb<u8>) -> Srgb {
    c.into_format()
}

fn rgba(c: Srgb<u8>) -> Srgba {
    Srgba::from(rgb(c))
}

const INTERFACE_FONT: &str = "Noto Sans";
const MONOSPACE_FONT: &str = "CaskaydiaCove Nerd Font";

fn icon_theme(is_dark: bool) -> &'static str {
    if is_dark { "breeze-dark" } else { "breeze" }
}

// Mirror of libcosmic 1.11 CosmicTk FontConfig RON format for backwards
// compatibility with apps built against older libcosmic versions.
#[derive(Serialize, Deserialize, PartialEq)]
enum Normal {
    Normal,
}

#[derive(Serialize, Deserialize, PartialEq)]
struct FontConfig {
    family: String,
    weight: Normal,
    stretch: Normal,
    style: Normal,
}

fn font(family: &str) -> FontConfig {
    FontConfig {
        family: family.into(),
        weight: Normal::Normal,
        stretch: Normal::Normal,
        style: Normal::Normal,
    }
}

/// Write key only when its stored value differs to avoid unnecessary app reloads.
fn set_if_changed<T: Serialize + DeserializeOwned + PartialEq>(
    cfg: &Config,
    key: &str,
    value: T,
) -> Result<bool, String> {
    if cfg.get::<T>(key).ok().as_ref() == Some(&value) {
        return Ok(false);
    }
    cfg.set(key, value).map_err(|e| e.to_string())?;
    Ok(true)
}

/// Update general libcosmic toolkit keys (com.system76.CosmicTk v1).
fn toolkit(is_dark: bool) -> Result<bool, String> {
    let cfg = Config::new("com.system76.CosmicTk", 1).map_err(|e| e.to_string())?;
    let mut changed = set_if_changed(&cfg, "icon_theme", String::from(icon_theme(is_dark)))?;
    changed |= set_if_changed(&cfg, "interface_font", font(INTERFACE_FONT))?;
    changed |= set_if_changed(&cfg, "monospace_font", font(MONOSPACE_FONT))?;
    changed |= set_if_changed(&cfg, "show_minimize", false)?;
    Ok(changed)
}

fn run() -> Result<bool, String> {
    let home = std::env::var_os("HOME").map(PathBuf::from).ok_or("HOME not set")?;
    let path = std::env::args_os()
        .nth(1)
        .map(PathBuf::from)
        .unwrap_or_else(|| home.join(".local/state/caelestia/scheme.json"));
    let raw = std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    let scheme: serde_json::Value = serde_json::from_str(&raw).map_err(|e| e.to_string())?;
    let c = scheme.get("colours").ok_or("scheme.json missing 'colours'")?;
    let is_dark = scheme.get("mode").and_then(|m| m.as_str()) != Some("light");

    let mut b = if is_dark { ThemeBuilder::dark() } else { ThemeBuilder::light() }
        .bg_color(rgba(hex(c, "surface")?))
        .primary_container_bg(rgba(hex(c, "surfaceContainer")?))
        .accent(rgb(hex(c, "primary")?))
        .success(rgb(hex(c, "success")?))
        .warning(rgb(hex(c, "yellow")?))
        .destructive(rgb(hex(c, "error")?))
        .neutral_tint(rgb(hex(c, "neutral_paletteKeyColor")?))
        .text_tint(rgb(hex(c, "onSurface")?))
        .icon_theme(icon_theme(is_dark))
        .font(INTERFACE_FONT)
        .mono_font(MONOSPACE_FONT);
    b.secondary_container_bg = Some(rgba(hex(c, "surfaceContainerHigh")?));
    b.frosted_windows = false;
    let mut theme = b.build();
    theme.name = String::from("Caelestia");

    // Round-trip through JSON to normalize floating-point precision before equality check.
    let theme: Theme = serde_json::to_string(&theme)
        .and_then(|s| serde_json::from_str(&s))
        .map_err(|e| e.to_string())?;

    let config = if is_dark { Theme::dark_config() } else { Theme::light_config() }
        .map_err(|e| e.to_string())?;
    let changed = match Theme::get_entry(&config) {
        Ok(cur) => cur != theme,
        Err(_) => true,
    };
    if changed {
        theme.write_entry(&config).map_err(|e| e.to_string())?;
    }

    // Ensure is_dark is explicitly persisted so libcosmic loads the custom theme.
    let mode_cfg = ThemeMode::config().map_err(|e| e.to_string())?;
    let mut changed = changed | set_if_changed(&mode_cfg, "is_dark", is_dark)?;
    changed |= set_if_changed(&mode_cfg, "auto_switch", false)?;
    Ok(toolkit(is_dark)? | changed)
}

fn main() -> ExitCode {
    match run() {
        Ok(changed) => {
            println!(
                "Caelestia -> COSMIC: {}",
                if changed { "theme updated" } else { "no changes" }
            );
            ExitCode::SUCCESS
        }
        Err(e) => {
            eprintln!("cosmic-theme-sync: {e}");
            ExitCode::FAILURE
        }
    }
}
