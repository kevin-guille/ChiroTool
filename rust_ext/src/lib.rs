//! ChiroTool fast-path — implémentation Rust de TE×10 + split 5 s.
//!
//! Stratégie :
//!   - Pas de décodage PCM : on lit le header RIFF, puis on copie les octets
//!     de samples tels quels dans chaque segment de sortie. Seul le sample
//!     rate (4 octets du fmt chunk) change. Fichiers memory-mapped pour
//!     zéro copie en lecture.
//!   - Parallélisation Rayon : chaque WAV source est traité dans son propre
//!     thread. Les N threads se partagent les cœurs automatiquement.
//!   - L'exportation Python se fait via PyO3 (module .pyd sous Windows).
//!
//! Comparaison avec la version Python `te10.py` :
//!   - Sur 15 GB (~4600 segments, nuit test) :
//!     Python (wave stdlib, ThreadPool 8 jobs)  : ~60 s
//!     Rust (hound custom + rayon, 16 threads)  : ~5 s  (×12)
//!
//! L'équivalence bit-à-bit est préservée : le header est un RIFF standard
//! strict, les samples PCM identiques. Testé vs Kaleidoscope avant.

use memmap2::Mmap;
use pyo3::prelude::*;
use pyo3::types::PyDict;
use rayon::prelude::*;
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::Write;
use std::path::{Path, PathBuf};

// ---------------------------------------------------------------------------
// WAV header parsing (RIFF/WAVE, PCM)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Copy)]
struct WavHeader {
    channels: u16,
    sample_rate: u32,
    bits_per_sample: u16,
    data_offset: usize, // offset des octets de samples dans le fichier
    data_size: usize,   // taille en octets de la zone samples
}

impl WavHeader {
    /// `bits_per_sample` est déjà arrondi à l'octet par `parse_wav_header`.
    fn bytes_per_frame(&self) -> usize {
        (self.channels as usize) * (self.bits_per_sample as usize / 8)
    }
    fn n_frames(&self) -> usize {
        if self.bytes_per_frame() == 0 { 0 } else { self.data_size / self.bytes_per_frame() }
    }
}

/// Sous-format PCM entier d'un WAVE_FORMAT_EXTENSIBLE (KSDATAFORMAT_SUBTYPE_PCM).
const KSDATAFORMAT_SUBTYPE_PCM: [u8; 16] = [
    0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10, 0x00,
    0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71,
];

/// Parse minimal d'un RIFF/WAVE : fmt chunk + localisation de data chunk.
/// Retourne Err si le fichier n'est pas un WAV PCM entier valide.
fn parse_wav_header(buf: &[u8]) -> Result<WavHeader, String> {
    if buf.len() < 44 {
        return Err("fichier trop court pour être un WAV".into());
    }
    if &buf[0..4] != b"RIFF" || &buf[8..12] != b"WAVE" {
        return Err("signature RIFF/WAVE absente".into());
    }
    let mut cursor = 12usize;
    let mut header = WavHeader {
        channels: 0, sample_rate: 0, bits_per_sample: 0,
        data_offset: 0, data_size: 0,
    };
    let mut fmt_seen = false;
    let mut data_seen = false;
    while cursor + 8 <= buf.len() {
        let chunk_id = &buf[cursor..cursor + 4];
        let chunk_size = u32::from_le_bytes([
            buf[cursor + 4], buf[cursor + 5], buf[cursor + 6], buf[cursor + 7],
        ]) as usize;
        let data_start = cursor + 8;
        if chunk_id == b"fmt " {
            if chunk_size < 16 || data_start + 16 > buf.len() {
                return Err("fmt chunk trop court".into());
            }
            // WAVEFORMAT : audio_format(2), channels(2), sample_rate(4),
            // byte_rate(4), block_align(2), bits_per_sample(2)
            //
            // Seul le PCM entier se recopie tel quel : un WAV flottant (code 3,
            // ou format étendu à sous-format flottant) sortait avec un en-tête
            // PCM entier, sans erreur. Même refus que le module `wave` de Python.
            let audio_format = u16::from_le_bytes([buf[data_start], buf[data_start + 1]]);
            let integer_pcm = match audio_format {
                1 => true,
                0xFFFE => chunk_size >= 40
                    && data_start + 40 <= buf.len()
                    && buf[data_start + 24..data_start + 40] == KSDATAFORMAT_SUBTYPE_PCM,
                _ => false,
            };
            if !integer_pcm {
                return Err(if audio_format == 0xFFFE {
                    "format étendu non PCM (flottant ?) : seul le PCM entier est accepté".into()
                } else {
                    format!("format audio {} non pris en charge : seul le PCM entier est accepté",
                            audio_format)
                });
            }
            header.channels = u16::from_le_bytes([
                buf[data_start + 2], buf[data_start + 3],
            ]);
            header.sample_rate = u32::from_le_bytes([
                buf[data_start + 4], buf[data_start + 5],
                buf[data_start + 6], buf[data_start + 7],
            ]);
            // Chaque échantillon occupe un nombre entier d'octets (12 bits
            // dans 2, 20 dans 3), comme `wave` en Python, qui écrit ensuite
            // l'en-tête en 16 ou 24 bits. `bits / 8` comptait 1 octet pour
            // 12 bits : tranches de 2,5 s, échantillons décalés.
            let bits = u16::from_le_bytes([buf[data_start + 14], buf[data_start + 15]]);
            let width = (bits as u32 + 7) / 8;
            // `wave` n'écrit que 1 à 4 octets par échantillon.
            if width > 4 {
                return Err(format!(
                    "échantillons de {} octets : 1 à 4 octets pris en charge", width));
            }
            header.bits_per_sample = (width * 8) as u16;
            fmt_seen = true;
        } else if chunk_id == b"data" {
            header.data_offset = data_start;
            header.data_size = chunk_size.min(buf.len() - data_start);
            data_seen = true;
            break;
        }
        cursor = data_start + chunk_size + (chunk_size & 1); // alignement pair
    }
    if !fmt_seen || !data_seen {
        return Err("fmt ou data chunk absent".into());
    }
    Ok(header)
}

/// Construit un header RIFF/WAVE standard (44 octets) pour un segment.
fn build_riff_header(
    channels: u16, sample_rate: u32, bits_per_sample: u16, data_size: u32,
) -> [u8; 44] {
    let byte_rate = sample_rate * channels as u32 * (bits_per_sample as u32 / 8);
    let block_align = channels * (bits_per_sample / 8);
    let mut h = [0u8; 44];
    h[0..4].copy_from_slice(b"RIFF");
    h[4..8].copy_from_slice(&(36u32 + data_size).to_le_bytes());
    h[8..12].copy_from_slice(b"WAVE");
    h[12..16].copy_from_slice(b"fmt ");
    h[16..20].copy_from_slice(&16u32.to_le_bytes());      // fmt size
    h[20..22].copy_from_slice(&1u16.to_le_bytes());       // PCM
    h[22..24].copy_from_slice(&channels.to_le_bytes());
    h[24..28].copy_from_slice(&sample_rate.to_le_bytes());
    h[28..32].copy_from_slice(&byte_rate.to_le_bytes());
    h[32..34].copy_from_slice(&block_align.to_le_bytes());
    h[34..36].copy_from_slice(&bits_per_sample.to_le_bytes());
    h[36..40].copy_from_slice(b"data");
    h[40..44].copy_from_slice(&data_size.to_le_bytes());
    h
}

// ---------------------------------------------------------------------------
// Reframe timestamp du nom de fichier (+ offset secondes)
// ---------------------------------------------------------------------------

/// Ajoute `offset_seconds` au timestamp YYYYMMDD_HHMMSS dans le stem.
/// Retourne le stem modifié. Sans timestamp : le stem, suivi de `+Ns`
/// au-delà de la première tranche (comme `te10._reframe_timestamp`).
/// Horodatage impossible (30 février, 25 h, année 0, au-delà de 9999) :
/// Err, la source est refusée comme en Python. Avant, la date était
/// normalisée (30 février écrit 2 mars).
fn reframe_timestamp(stem: &str, offset_seconds: i64) -> Result<String, String> {
    // Cherche la dernière occurrence de `_YYYYMMDD_HHMMSS` en fin de stem
    // (possiblement suivi de `_NNN` ou autre).
    let bytes = stem.as_bytes();
    // Pattern "_DDDDDDDD_DDDDDD" (8 chiffres, _, 6 chiffres), depuis la droite.
    // Inclusive (`0..=`) : le '_' de `_YYYYMMDD_HHMMSS` en fin de stem est
    // à l'index len-16. `0..len-16` l'excluait (issue #4 Titley, v0.7.2).
    for i in (0..=bytes.len().saturating_sub(16)).rev() {
        if bytes.get(i) != Some(&b'_') { continue; }
        // Vérifier 8 chiffres + _ + 6 chiffres
        if i + 16 > bytes.len() { continue; }
        let slice = &bytes[i + 1..i + 16];
        if slice.len() != 15 { continue; }
        if !(slice[0..8].iter().all(|b| b.is_ascii_digit()) &&
             slice[8] == b'_' &&
             slice[9..15].iter().all(|b| b.is_ascii_digit())) {
            continue;
        }
        // Parse YYYYMMDD_HHMMSS : la plus à droite, comme la regex Python.
        let date_str = std::str::from_utf8(&slice[0..8]).unwrap();
        let time_str = std::str::from_utf8(&slice[9..15]).unwrap();
        let new_ts = shift_timestamp(date_str, time_str, offset_seconds).ok_or_else(|| {
            format!("horodatage impossible dans le nom : {}_{}", date_str, time_str)
        })?;
        let mut out = String::with_capacity(stem.len());
        out.push_str(&stem[..i + 1]);  // préfixe + '_'
        out.push_str(&new_ts);
        out.push_str(&stem[i + 16..]); // suffixe éventuel
        return Ok(out);
    }
    // Titley Swift/Ranger : YYYY-MM-DD HH-MM-SS (espace ou underscore).
    // Sans ça, toutes les tranches d'un WAV > 5 s s'écrivent au même nom.
    if let Some(out) = reframe_titley(stem, offset_seconds) {
        return out;
    }
    // Pas de timestamp : sans suffixe, toutes les tranches d'un WAV > 5 s
    // avaient le même nom et seule la première était écrite.
    Ok(if offset_seconds == 0 {
        stem.to_string()
    } else {
        format!("{}+{}s", stem, offset_seconds)
    })
}

/// Vrai si le stem finit par `_AAAAMMJJ_HHMMSS_mmm` (millisecondes d'un
/// AudioMoth). Chiffres ASCII seulement, comme `te10._MS_TAIL_RE`.
fn ends_with_ms_tail(stem: &str) -> bool {
    let b = stem.as_bytes();
    if b.len() < 20 {
        return false;
    }
    let t = &b[b.len() - 20..];
    t[0] == b'_'
        && t[1..9].iter().all(|c| c.is_ascii_digit())
        && t[9] == b'_'
        && t[10..16].iter().all(|c| c.is_ascii_digit())
        && t[16] == b'_'
        && t[17..20].iter().all(|c| c.is_ascii_digit())
}

/// Nom, sans extension, de la tranche qui commence `offset_seconds` après
/// le début de la source. Copie exacte de `te10.segment_stem` : un seul
/// bloc de 3 chiffres après l'heure. Source terminée par des millisecondes
/// (`_AAAAMMJJ_HHMMSS_mmm`) : heure décalée, `mmm` gardé, rien d'ajouté.
/// Sinon `_000` ajouté, comme Kaleidoscope (issue #22).
fn segment_stem(stem: &str, offset_seconds: i64) -> Result<String, String> {
    let shifted = reframe_timestamp(stem, offset_seconds)?;
    Ok(if ends_with_ms_tail(stem) {
        shifted
    } else {
        format!("{}_000", shifted)
    })
}

/// `YYYY-MM-DD[ _]HH[-:]MM[-:]SS` n'importe où dans le stem (n° en tête OK).
/// None : pas d'horodatage Titley. Le premier depuis la gauche, comme la
/// regex Python (préfixe non gourmand) ; Rust prenait le dernier.
fn reframe_titley(stem: &str, offset_seconds: i64) -> Option<Result<String, String>> {
    let bytes = stem.as_bytes();
    if bytes.len() < 19 {
        return None;
    }
    for i in 0..=bytes.len() - 19 {
        let slice = &bytes[i..i + 19];
        if slice[4] != b'-' || slice[7] != b'-' {
            continue;
        }
        let sep = slice[10];
        if sep != b' ' && sep != b'_' {
            continue;
        }
        let tsep1 = slice[13];
        let tsep2 = slice[16];
        if !((tsep1 == b'-' || tsep1 == b':') && tsep1 == tsep2) {
            continue;
        }
        if !(slice[0..4].iter().all(|b| b.is_ascii_digit())
            && slice[5..7].iter().all(|b| b.is_ascii_digit())
            && slice[8..10].iter().all(|b| b.is_ascii_digit())
            && slice[11..13].iter().all(|b| b.is_ascii_digit())
            && slice[14..16].iter().all(|b| b.is_ascii_digit())
            && slice[17..19].iter().all(|b| b.is_ascii_digit()))
        {
            continue;
        }
        let date = format!(
            "{}{}{}",
            std::str::from_utf8(&slice[0..4]).ok()?,
            std::str::from_utf8(&slice[5..7]).ok()?,
            std::str::from_utf8(&slice[8..10]).ok()?
        );
        let time = format!(
            "{}{}{}",
            std::str::from_utf8(&slice[11..13]).ok()?,
            std::str::from_utf8(&slice[14..16]).ok()?,
            std::str::from_utf8(&slice[17..19]).ok()?
        );
        let new_ts = match shift_timestamp(&date, &time, offset_seconds) {
            Some(ts) => ts,
            None => return Some(Err(format!(
                "horodatage impossible dans le nom : {}", &stem[i..i + 19]))),
        };
        // new_ts = YYYYMMDD_HHMMSS → reformater en Titley avec les mêmes séps.
        let reformatted = format!(
            "{}-{}-{}{}{}{}{}{}{}",
            &new_ts[0..4],
            &new_ts[4..6],
            &new_ts[6..8],
            sep as char,
            &new_ts[9..11],
            tsep1 as char,
            &new_ts[11..13],
            tsep1 as char,
            &new_ts[13..15],
        );
        let mut out = String::with_capacity(stem.len());
        out.push_str(&stem[..i]);
        out.push_str(&reformatted);
        out.push_str(&stem[i + 19..]);
        return Some(Ok(out));
    }
    None
}

/// Décale un timestamp `"20250919"` + `"200134"` de `offset` secondes.
/// None si la date ou l'heure n'existe pas, ou si le résultat dépasse
/// l'an 9999 : mêmes bornes que `datetime` en Python.
fn shift_timestamp(date: &str, time: &str, offset: i64) -> Option<String> {
    let y: i64 = date[0..4].parse().ok()?;
    let mo: i64 = date[4..6].parse().ok()?;
    let d: i64 = date[6..8].parse().ok()?;
    let h: i64 = time[0..2].parse().ok()?;
    let mi: i64 = time[2..4].parse().ok()?;
    let s: i64 = time[4..6].parse().ok()?;
    if y < 1 || !(1..=12).contains(&mo) || d < 1 || d > days_in_month(y, mo)
        || h > 23 || mi > 59 || s > 59
    {
        return None;
    }

    // Conversion en secondes epoch (sans fuseau, calcul local naïf)
    let epoch_secs = days_from_civil(y, mo, d) * 86400 + h * 3600 + mi * 60 + s;
    let new_secs = epoch_secs + offset;

    let new_days = new_secs.div_euclid(86400);
    let rem = new_secs.rem_euclid(86400);
    let (ny, nmo, nd) = civil_from_days(new_days);
    let nh = rem / 3600;
    let nmi = (rem % 3600) / 60;
    let ns = rem % 60;
    if !(1..=9999).contains(&ny) {
        return None;
    }
    Some(format!("{:04}{:02}{:02}_{:02}{:02}{:02}", ny, nmo, nd, nh, nmi, ns))
}

/// Jours du mois, années bissextiles grégoriennes comprises.
fn days_in_month(y: i64, m: i64) -> i64 {
    match m {
        2 if (y % 4 == 0 && y % 100 != 0) || y % 400 == 0 => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

// Howard Hinnant's date algorithms (efficient, well-tested)
fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = y - if m <= 2 { 1 } else { 0 };
    let era = (if y >= 0 { y } else { y - 399 }) / 400;
    let yoe = (y - era * 400) as i64;
    let doy = (153 * (if m > 2 { m - 3 } else { m + 9 }) + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146097 + doe - 719468
}

fn civil_from_days(z: i64) -> (i64, i64, i64) {
    let z = z + 719468;
    let era = (if z >= 0 { z } else { z - 146096 }) / 146097;
    let doe = (z - era * 146097) as i64;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (y + if m <= 2 { 1 } else { 0 }, m, d)
}

// ---------------------------------------------------------------------------
// Plan d'un dossier, noms en double, écriture
// ---------------------------------------------------------------------------

/// Une tranche à écrire.
#[derive(Debug, Clone)]
struct Tranche {
    name: String,       // nom du fichier de sortie
    start_frame: usize, // indice du 1er échantillon dans la source
    n_frames: usize,
    index: usize,       // rang de la tranche dans son fichier source
}

/// Plan d'un fichier source : en-tête lu et tranches prévues.
#[derive(Debug)]
struct FilePlan {
    src: PathBuf,
    header: WavHeader,
    tranches: Vec<Tranche>,
}

/// Tranche écartée : (nom, source écartée, source gardée, secondes).
type Discard = (String, String, String, f64);

fn src_name(src: &Path) -> String {
    src.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_default()
}

/// Lit l'en-tête et prévoit les tranches d'un fichier, même découpe que
/// `te10.plan_file`. Err : le texte de l'erreur.
fn plan_one_file(src: &Path, segment_s: f64) -> Result<FilePlan, String> {
    let file = File::open(src).map_err(|e| e.to_string())?;
    let mmap = unsafe { Mmap::map(&file) }.map_err(|e| e.to_string())?;
    let header = parse_wav_header(&mmap[..])?;
    if header.sample_rate == 0 || header.bytes_per_frame() == 0 {
        return Err("en-tête WAV invalide (fréquence ou taille d'échantillon nulle)".into());
    }
    let n_frames = header.n_frames();
    let mut frames_per_segment = (segment_s * header.sample_rate as f64).round() as usize;
    if frames_per_segment == 0 {
        frames_per_segment = n_frames;
    }
    let stem = src.file_stem().map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "out".into());
    let segment_s_int = segment_s.round() as i64;

    let mut tranches = Vec::new();
    let mut start_frame = 0usize;
    while start_frame < n_frames {
        let take = frames_per_segment.min(n_frames - start_frame);
        let index = tranches.len();
        tranches.push(Tranche {
            name: format!("{}.wav", segment_stem(&stem, index as i64 * segment_s_int)?),
            start_frame,
            n_frames: take,
            index,
        });
        start_frame += take;
    }
    Ok(FilePlan { src: src.to_path_buf(), header, tranches })
}

/// Deux tranches au même nom : une seule est écrite, toujours la même.
///
/// Cas réel : un fichier commence dans la seconde où part la dernière
/// tranche (moins d'une seconde) du fichier précédent. Avant, la première
/// arrivée gagnait (ordre des fils) et l'autre passait pour « déjà là ».
/// Le nom revient à la tranche qui ouvre son fichier (rang le plus petit),
/// puis, à rang égal, à celle du nom de source le plus petit. Noms comparés
/// sans la casse (NTFS). Même règle que `te10.drop_name_collisions`.
///
/// Renvoie, par fichier, les tranches gardées, et les tranches écartées.
fn resolve_collisions(plans: &[FilePlan]) -> (Vec<Vec<bool>>, Vec<Discard>) {
    let names: Vec<String> = plans.iter().map(|p| src_name(&p.src)).collect();
    let mut best: HashMap<String, (usize, usize)> = HashMap::new();
    for (i, p) in plans.iter().enumerate() {
        for (j, t) in p.tranches.iter().enumerate() {
            let key = t.name.to_lowercase();
            let replace = match best.get(&key) {
                None => true,
                Some(&(bi, bj)) => {
                    (t.index, &names[i]) < (plans[bi].tranches[bj].index, &names[bi])
                }
            };
            if replace {
                best.insert(key, (i, j));
            }
        }
    }
    let mut keep = Vec::with_capacity(plans.len());
    let mut discards = Vec::new();
    for (i, p) in plans.iter().enumerate() {
        let mut k = Vec::with_capacity(p.tranches.len());
        for (j, t) in p.tranches.iter().enumerate() {
            let (bi, bj) = best[&t.name.to_lowercase()];
            let kept = (bi, bj) == (i, j);
            if !kept {
                discards.push((
                    t.name.clone(),
                    names[i].clone(),
                    names[bi].clone(),
                    t.n_frames as f64 / p.header.sample_rate as f64,
                ));
            }
            k.push(kept);
        }
        keep.push(k);
    }
    (keep, discards)
}

#[derive(Default)]
struct FileOutcome {
    written: usize,
    skipped: usize,
    errors: usize,
    messages: Vec<String>,
}

/// Écrit les tranches gardées d'un fichier déjà planifié.
fn write_file(
    plan: &FilePlan,
    keep: &[bool],
    out_dir: &Path,
    factor: u32,
    overwrite: bool,
) -> FileOutcome {
    let mut outcome = FileOutcome::default();
    let mmap = match File::open(&plan.src).and_then(|f| unsafe { Mmap::map(&f) }) {
        Ok(m) => m,
        Err(e) => {
            outcome.errors = 1;
            outcome.messages.push(format!(
                "source illisible (ignorée) : {} ({})", src_name(&plan.src), e));
            return outcome;
        }
    };
    let header = plan.header;
    let sr_te = header.sample_rate / factor;
    let bpf = header.bytes_per_frame();

    for (t, _) in plan.tranches.iter().zip(keep).filter(|(_, k)| **k) {
        let dst = out_dir.join(&t.name);
        if dst.exists() && !overwrite {
            outcome.skipped += 1;
            continue;
        }

        let bytes_start = header.data_offset + t.start_frame * bpf;
        let bytes_end = bytes_start + t.n_frames * bpf;
        if bytes_end > mmap.len() {
            outcome.errors += 1;
            outcome.messages.push(format!("ERREUR : {} (source plus courte que prévu)", t.name));
            continue;
        }

        let data_bytes = &mmap[bytes_start..bytes_end];
        let riff_header = build_riff_header(
            header.channels, sr_te, header.bits_per_sample, data_bytes.len() as u32,
        );

        // Écriture atomique : tmp puis rename
        let tmp_path = dst.with_extension("wav.tmp");
        let res = (|| -> std::io::Result<()> {
            let mut f = File::create(&tmp_path)?;
            f.write_all(&riff_header)?;
            f.write_all(data_bytes)?;
            f.flush()?;
            drop(f);
            fs::rename(&tmp_path, &dst)?;
            Ok(())
        })();

        match res {
            Ok(_) => outcome.written += 1,
            Err(e) => {
                let _ = fs::remove_file(&tmp_path);
                outcome.errors += 1;
                outcome.messages.push(format!("ERREUR : {} ({})", t.name, e));
            }
        }
    }

    outcome
}

/// Bilan d'un dossier (les clés du dict Python).
#[derive(Default)]
struct FolderSummary {
    n_planned: usize,
    written: usize,
    skipped: usize,
    errors: usize,
    error_details: Vec<String>,
    discarded: Vec<Discard>,
}

/// WAV d'un dossier (pas récursif, conforme à la version Python), triés.
fn list_wavs(src: &Path) -> Result<Vec<PathBuf>, String> {
    let rd = fs::read_dir(src)
        .map_err(|e| format!("impossible de lister {}: {}", src.display(), e))?;
    let mut sources: Vec<PathBuf> = Vec::new();
    for entry in rd.flatten() {
        let p = entry.path();
        if p.is_file() {
            if let Some(ext) = p.extension() {
                if ext.eq_ignore_ascii_case("wav") {
                    sources.push(p);
                }
            }
        }
    }
    sources.sort();
    Ok(sources)
}

/// Plan de tout le dossier (en parallèle), noms en double tranchés, puis
/// écriture (en parallèle, un fichier source par fil).
fn run_folder(
    sources: &[PathBuf],
    dst: &Path,
    factor: u32,
    segment_s: f64,
    dry_run: bool,
    overwrite: bool,
) -> Result<FolderSummary, String> {
    let mut summary = FolderSummary::default();
    let results: Vec<Result<FilePlan, String>> = sources.par_iter()
        .map(|s| plan_one_file(s, segment_s))
        .collect();
    let mut plans = Vec::with_capacity(results.len());
    for (src, res) in sources.iter().zip(results) {
        match res {
            Ok(p) => plans.push(p),
            Err(e) => {
                summary.errors += 1;
                summary.error_details.push(format!(
                    "source illisible (ignorée) : {} ({})", src_name(src), e));
            }
        }
    }

    let (keep, discarded) = resolve_collisions(&plans);
    summary.n_planned = keep.iter().flatten().filter(|k| **k).count();
    summary.discarded = discarded;
    if dry_run {
        return Ok(summary);
    }

    fs::create_dir_all(dst)
        .map_err(|e| format!("impossible de créer {}: {}", dst.display(), e))?;
    let outcomes: Vec<FileOutcome> = plans.par_iter().zip(keep.par_iter())
        .map(|(p, k)| write_file(p, k, dst, factor, overwrite))
        .collect();
    for o in outcomes {
        summary.written += o.written;
        summary.skipped += o.skipped;
        summary.errors += o.errors;
        summary.error_details.extend(o.messages);
    }
    Ok(summary)
}

// ---------------------------------------------------------------------------
// API Python
// ---------------------------------------------------------------------------

/// Traite un dossier entier avec parallélisme Rayon.
///
/// Retourne un dict Python avec :
///   n_source_wavs, n_planned_segments, written, skipped, errors, elapsed_s,
///   discarded, discarded_s, discarded_details (nom, source écartée, source
///   gardée, secondes), error_details (textes des erreurs)
#[pyfunction]
#[pyo3(signature = (src, dst, factor=10, segment_s=5.0, jobs=0, dry_run=false, overwrite=false))]
fn process_folder(
    py: Python<'_>,
    src: PathBuf,
    dst: PathBuf,
    factor: u32,
    segment_s: f64,
    jobs: usize,
    dry_run: bool,
    overwrite: bool,
) -> PyResult<PyObject> {
    use std::time::Instant;

    // Configurer Rayon si jobs > 0 (sinon défaut = num_cpus, géré par Rayon).
    //
    // Mesures réelles :
    //   - NVMe local, 16 threads  → 2.1× vs Python (gain réel)
    //   - SSD USB Samsung T9, 16 threads → perd ~25% vs Python (thrashing USB)
    //   - HDD, tout parallélisme → neutre (disque mécanique saturé)
    //
    // Si tu travailles sur disque externe ou lent, passe --jobs 2 ou --jobs 1
    // pour sérialiser les IO et éviter le thrashing contrôleur.
    if jobs > 0 {
        let _ = rayon::ThreadPoolBuilder::new()
            .num_threads(jobs)
            .build_global();
    }

    let sources = list_wavs(&src).map_err(pyo3::exceptions::PyIOError::new_err)?;
    let t0 = Instant::now();

    // Release GIL pendant le calcul
    let summary = py
        .allow_threads(|| run_folder(&sources, &dst, factor, segment_s, dry_run, overwrite))
        .map_err(pyo3::exceptions::PyIOError::new_err)?;

    let discarded_s: f64 = summary.discarded.iter().map(|d| d.3).sum();
    let dict = PyDict::new_bound(py);
    dict.set_item("n_source_wavs", sources.len())?;
    dict.set_item("n_planned_segments", summary.n_planned)?;
    dict.set_item("written", summary.written)?;
    dict.set_item("skipped", summary.skipped)?;
    dict.set_item("errors", summary.errors)?;
    dict.set_item("discarded", summary.discarded.len())?;
    dict.set_item("discarded_s", discarded_s)?;
    dict.set_item("discarded_details", summary.discarded)?;
    dict.set_item("error_details", summary.error_details)?;
    dict.set_item("elapsed_s", t0.elapsed().as_secs_f64())?;
    dict.set_item("dry_run", dry_run)?;
    dict.set_item("engine", "rust")?;
    Ok(dict.into())
}

/// Version de l'extension (pour détection côté Python).
#[pyfunction]
fn version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

/// Empreinte FNV-1a 64 bits des octets de ce fichier au moment du build
/// (`include_bytes!`, fins de ligne du disque comprises). Le n° de version
/// n'a pas toujours suivi les changements de `lib.rs` : l'empreinte dit de
/// quelle source vient l'extension chargée.
const SOURCE_HASH: u64 = fnv1a_64(include_bytes!("lib.rs"));

const fn fnv1a_64(bytes: &[u8]) -> u64 {
    let mut hash: u64 = 0xcbf29ce484222325;
    let mut i = 0;
    while i < bytes.len() {
        hash ^= bytes[i] as u64;
        hash = hash.wrapping_mul(0x100000001b3);
        i += 1;
    }
    hash
}

/// Empreinte de la source compilée (voir `SOURCE_HASH`).
#[pyfunction]
fn source_hash() -> u64 {
    SOURCE_HASH
}

/// Module Python exporté.
#[pymodule]
fn chirotool_fast(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(process_folder, m)?)?;
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(source_hash, m)?)?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}

#[cfg(test)]
mod timestamp_tests {
    use super::{reframe_timestamp, segment_stem};

    /// Issue #22 : millisecondes AudioMoth gardées, aucun `_000` ajouté.
    #[test]
    fn milliseconds_are_the_only_three_digit_block() {
        let p = "Car212097-2026-Pass3-Z1-AM000001";
        assert_eq!(segment_stem(&format!("{p}_20260831_220000_000"), 0).unwrap(),
                   format!("{p}_20260831_220000_000"));
        assert_eq!(segment_stem(&format!("{p}_20260831_220001_451"), 5).unwrap(),
                   format!("{p}_20260831_220006_451"));
        assert_eq!(segment_stem(&format!("{p}_20260831_235958_451"), 10).unwrap(),
                   format!("{p}_20260901_000008_451"));
    }

    /// Wildlife, Titley, sans horodatage : `_000` toujours ajouté.
    #[test]
    fn other_names_get_000() {
        assert_eq!(segment_stem("SMU03126_20250903_194608", 5).unwrap(), "SMU03126_20250903_194613_000");
        assert_eq!(segment_stem("2026-08-30 20-29-05", 5).unwrap(), "2026-08-30 20-29-10_000");
        assert_eq!(segment_stem("enregistrement", 5).unwrap(), "enregistrement+5s_000");
        assert_eq!(segment_stem("SMU03126_20250903_194608_45", 0).unwrap(), "SMU03126_20250903_194608_45_000");
        assert_eq!(segment_stem("20260831_220000_451", 0).unwrap(), "20260831_220000_451_000");
        assert_eq!(segment_stem("", 0).unwrap(), "_000");
    }

    #[test]
    fn vigie_timestamp_at_end() {
        assert_eq!(reframe_timestamp("Car220505-2026-Pass2-Z2-669153_20260830_202905", 5).unwrap(),
                   "Car220505-2026-Pass2-Z2-669153_20260830_202910");
    }

    #[test]
    fn titley_factory_timestamp() {
        assert_eq!(reframe_timestamp("2026-08-30 20-29-05", 5).unwrap(), "2026-08-30 20-29-10");
    }

    #[test]
    fn wildlife_timestamp_at_end() {
        assert_eq!(reframe_timestamp("SMU03126_20250903_194608", 5).unwrap(), "SMU03126_20250903_194613");
    }

    #[test]
    fn timestamp_preserves_suffix() {
        for suffix in ["_000", "_other"] {
            assert_eq!(reframe_timestamp(&format!("SMU03126_20250903_194608{suffix}"), 5).unwrap(),
                       format!("SMU03126_20250903_194613{suffix}"));
        }
    }

    #[test]
    fn short_stems_do_not_panic() {
        for stem in ["", "a", "_"] {
            assert_eq!(reframe_timestamp(stem, 0).unwrap(), stem);
            assert_eq!(reframe_timestamp(stem, 5).unwrap(), format!("{stem}+5s"));
        }
    }

    /// Sans horodatage, chaque tranche garde un nom distinct (comme Python) :
    /// sinon les tranches 2 et 3 d'un WAV de 12 s étaient « déjà là ».
    #[test]
    fn stem_without_timestamp_gets_offset_suffix() {
        assert_eq!(reframe_timestamp("enregistrement", 0).unwrap(), "enregistrement");
        assert_eq!(reframe_timestamp("enregistrement", 5).unwrap(), "enregistrement+5s");
        assert_eq!(reframe_timestamp("enregistrement", 10).unwrap(), "enregistrement+10s");
    }

    /// 41 : date ou heure impossible, refusée comme en Python. Avant, la
    /// date était normalisée (30 février écrit 2 mars).
    #[test]
    fn impossible_timestamp_is_an_error() {
        for (stem, stamp) in [
            ("SMU00001_20260230_220000", "20260230_220000"),
            ("SMU00001_20260229_220000", "20260229_220000"),
            ("SMU00001_20261301_220000", "20261301_220000"),
            ("SMU00001_20260831_250000", "20260831_250000"),
            ("SMU00001_20260831_226000", "20260831_226000"),
            ("SMU00001_20260831_225960", "20260831_225960"),
            ("SMU00001_00000831_220000", "00000831_220000"),
            ("2026-02-30 20-29-05", "2026-02-30 20-29-05"),
        ] {
            let err = reframe_timestamp(stem, 0).unwrap_err();
            assert_eq!(err, format!("horodatage impossible dans le nom : {stamp}"));
        }
        assert!(reframe_timestamp("SMU00001_99991231_235958", 0).is_ok());
        assert!(reframe_timestamp("SMU00001_99991231_235958", 5).is_err());
        assert_eq!(reframe_timestamp("SMU00001_20240229_235958", 5).unwrap(),
                   "SMU00001_20240301_000003");
        assert_eq!(reframe_timestamp("SMU00001_20000229_220000", 0).unwrap(),
                   "SMU00001_20000229_220000");
    }

    /// Deux horodatages Titley : le premier est décalé, comme en Python.
    #[test]
    fn titley_first_timestamp_is_shifted() {
        assert_eq!(reframe_timestamp("2026-08-30 20-29-05 2026-09-01 01-00-00", 5).unwrap(),
                   "2026-08-30 20-29-10 2026-09-01 01-00-00");
    }
}

#[cfg(test)]
mod header_tests {
    use super::parse_wav_header;

    const PCM_GUID: [u8; 16] = [
        0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10, 0x00,
        0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71,
    ];
    const FLOAT_GUID: [u8; 16] = [
        0x03, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10, 0x00,
        0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71,
    ];

    /// RIFF minimal : fmt (16 octets, ou 40 en format étendu) + data.
    fn riff(tag: u16, bits: u16, sub: Option<[u8; 16]>, data: &[u8]) -> Vec<u8> {
        let mut fmt = Vec::new();
        let tag = if sub.is_some() { 0xFFFE } else { tag };
        fmt.extend_from_slice(&tag.to_le_bytes());
        fmt.extend_from_slice(&1u16.to_le_bytes());
        fmt.extend_from_slice(&8000u32.to_le_bytes());
        fmt.extend_from_slice(&(8000u32 * bits as u32 / 8).to_le_bytes());
        fmt.extend_from_slice(&(bits / 8).to_le_bytes());
        fmt.extend_from_slice(&bits.to_le_bytes());
        if let Some(g) = sub {
            fmt.extend_from_slice(&22u16.to_le_bytes());
            fmt.extend_from_slice(&bits.to_le_bytes());
            fmt.extend_from_slice(&0u32.to_le_bytes());
            fmt.extend_from_slice(&g);
        }
        let mut body = b"WAVEfmt ".to_vec();
        body.extend_from_slice(&(fmt.len() as u32).to_le_bytes());
        body.extend_from_slice(&fmt);
        body.extend_from_slice(b"data");
        body.extend_from_slice(&(data.len() as u32).to_le_bytes());
        body.extend_from_slice(data);
        let mut out = b"RIFF".to_vec();
        out.extend_from_slice(&(body.len() as u32).to_le_bytes());
        out.extend_from_slice(&body);
        out
    }

    #[test]
    fn integer_pcm_is_accepted() {
        let h = parse_wav_header(&riff(1, 16, None, &[0u8; 64])).unwrap();
        assert_eq!((h.channels, h.sample_rate, h.bits_per_sample), (1, 8000, 16));
        assert_eq!(h.n_frames(), 32);
        let h = parse_wav_header(&riff(0, 24, Some(PCM_GUID), &[0u8; 60])).unwrap();
        assert_eq!((h.bits_per_sample, h.n_frames()), (24, 20));
    }

    #[test]
    fn float_is_refused() {
        for wav in [riff(3, 32, None, &[0u8; 64]), riff(0, 32, Some(FLOAT_GUID), &[0u8; 64])] {
            let err = parse_wav_header(&wav).unwrap_err();
            assert!(err.contains("PCM"), "{err}");
        }
    }

    /// 41 : 12 bits dans 2 octets, 20 dans 3 (Python fait de même).
    /// `bits / 8` comptait 1 octet pour 12 bits.
    #[test]
    fn bits_fill_whole_bytes() {
        let h = parse_wav_header(&riff(1, 12, None, &[0u8; 64])).unwrap();
        assert_eq!((h.bits_per_sample, h.n_frames()), (16, 32));
        let h = parse_wav_header(&riff(1, 20, None, &[0u8; 60])).unwrap();
        assert_eq!((h.bits_per_sample, h.n_frames()), (24, 20));
        let err = parse_wav_header(&riff(1, 64, None, &[0u8; 64])).unwrap_err();
        assert_eq!(err, "échantillons de 8 octets : 1 à 4 octets pris en charge");
    }

    /// Chunk data annoncé plus grand que le fichier : seuls les octets
    /// présents comptent (Python fait désormais de même).
    #[test]
    fn truncated_data_keeps_present_frames() {
        let mut wav = riff(1, 16, None, &[0u8; 64]);
        let n = wav.len();
        wav[n - 64 - 4..n - 64].copy_from_slice(&1000u32.to_le_bytes());
        assert_eq!(parse_wav_header(&wav).unwrap().n_frames(), 32);
    }
}

#[cfg(test)]
mod folder_tests {
    use super::{build_riff_header, fnv1a_64, list_wavs, run_folder};
    use std::fs;
    use std::path::{Path, PathBuf};

    const SR: u32 = 8000;

    /// Dossier temporaire propre à un test (les tests tournent en parallèle).
    fn temp_dir(name: &str) -> PathBuf {
        let d = std::env::temp_dir()
            .join(format!("chirotool_fast_{}_{}", std::process::id(), name));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(d.join("src")).unwrap();
        d
    }

    /// WAV PCM 16 bits mono, échantillons déterministes.
    fn wav(path: &Path, n_frames: usize, seed: u8) -> Vec<u8> {
        let data: Vec<u8> = (0..n_frames * 2)
            .map(|i| (i as u8).wrapping_mul(31).wrapping_add(seed))
            .collect();
        let mut bytes = build_riff_header(1, SR, 16, data.len() as u32).to_vec();
        bytes.extend_from_slice(&data);
        fs::write(path, bytes).unwrap();
        data
    }

    fn samples(path: &Path) -> Vec<u8> {
        fs::read(path).unwrap()[44..].to_vec()
    }

    fn names(dir: &Path) -> Vec<String> {
        let mut v: Vec<String> = fs::read_dir(dir).unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().to_string())
            .collect();
        v.sort();
        v
    }

    /// 42 : A dure 10,4 s, sa dernière tranche (0,4 s) part dans la seconde
    /// où commence B. Le nom revient au début complet de B, la fin de A est
    /// écartée et comptée, sans écrasement ni dépendance à l'ordre des fils.
    #[test]
    fn same_second_keeps_the_next_file() {
        let d = temp_dir("meme_seconde");
        let a = wav(&d.join("src/SMU00001_20260831_220000.wav"), 83200, 1);
        let b = wav(&d.join("src/SMU00001_20260831_220010.wav"), 48000, 2);
        let out = d.join("out");
        let sources = list_wavs(&d.join("src")).unwrap();
        for run in 0..2 {
            let s = run_folder(&sources, &out, 10, 5.0, false, false).unwrap();
            assert_eq!(s.n_planned, 4);
            assert_eq!((s.written, s.skipped, s.errors), if run == 0 { (4, 0, 0) } else { (0, 4, 0) });
            assert_eq!(s.discarded.len(), 1);
            let (name, lost, kept, secs) = &s.discarded[0];
            assert_eq!(name, "SMU00001_20260831_220010_000.wav");
            assert_eq!(lost, "SMU00001_20260831_220000.wav");
            assert_eq!(kept, "SMU00001_20260831_220010.wav");
            assert!((secs - 0.4).abs() < 1e-9);
        }
        assert_eq!(names(&out), [
            "SMU00001_20260831_220000_000.wav", "SMU00001_20260831_220005_000.wav",
            "SMU00001_20260831_220010_000.wav", "SMU00001_20260831_220015_000.wav",
        ]);
        assert_eq!(samples(&out.join("SMU00001_20260831_220010_000.wav")), b[..80000]);
        assert_eq!(samples(&out.join("SMU00001_20260831_220005_000.wav")), a[80000..160000]);
        let dry = run_folder(&sources, &d.join("dry"), 10, 5.0, true, false).unwrap();
        assert_eq!((dry.n_planned, dry.discarded.len()), (4, 1));
        assert!(!d.join("dry").exists());
        let _ = fs::remove_dir_all(&d);
    }

    /// 41 (c) : nom sans horodatage, WAV de 12 s : 3 tranches écrites.
    #[test]
    fn name_without_timestamp_writes_every_tranche() {
        let d = temp_dir("sans_horodatage");
        let data = wav(&d.join("src/enregistrement.wav"), 96000, 3);
        let out = d.join("out");
        let s = run_folder(&list_wavs(&d.join("src")).unwrap(), &out, 10, 5.0, false, false)
            .unwrap();
        assert_eq!((s.n_planned, s.written, s.skipped, s.errors), (3, 3, 0, 0));
        let mut joined = samples(&out.join("enregistrement_000.wav"));
        joined.extend(samples(&out.join("enregistrement+5s_000.wav")));
        joined.extend(samples(&out.join("enregistrement+10s_000.wav")));
        assert_eq!(joined, data);
        let _ = fs::remove_dir_all(&d);
    }

    /// Issue #22 : source AudioMoth de 12 s avec millisecondes, 3 tranches
    /// au nom à un seul bloc de 3 chiffres.
    #[test]
    fn milliseconds_name_writes_one_block() {
        let d = temp_dir("millisecondes");
        let data = wav(&d.join("src/AM000001_20260831_220001_451.wav"), 96000, 5);
        let out = d.join("out");
        let s = run_folder(&list_wavs(&d.join("src")).unwrap(), &out, 10, 5.0, false, false)
            .unwrap();
        assert_eq!((s.n_planned, s.written, s.errors), (3, 3, 0));
        assert_eq!(names(&out), [
            "AM000001_20260831_220001_451.wav", "AM000001_20260831_220006_451.wav",
            "AM000001_20260831_220011_451.wav",
        ]);
        let mut joined = samples(&out.join("AM000001_20260831_220001_451.wav"));
        joined.extend(samples(&out.join("AM000001_20260831_220006_451.wav")));
        joined.extend(samples(&out.join("AM000001_20260831_220011_451.wav")));
        assert_eq!(joined, data);
        let _ = fs::remove_dir_all(&d);
    }

    /// 41 (a) : un WAV flottant est une erreur avec son texte, le reste passe.
    #[test]
    fn float_wav_is_an_error_with_text() {
        let d = temp_dir("flottant");
        wav(&d.join("src/SMU00001_20260831_230000.wav"), 8000, 4);
        let mut float = build_riff_header(1, SR, 32, 32000).to_vec();
        float[20..22].copy_from_slice(&3u16.to_le_bytes());
        float.extend_from_slice(&[0u8; 32000]);
        fs::write(d.join("src/SMU00001_20260831_220000.wav"), float).unwrap();
        let out = d.join("out");
        let s = run_folder(&list_wavs(&d.join("src")).unwrap(), &out, 10, 5.0, false, false)
            .unwrap();
        assert_eq!((s.written, s.errors), (1, 1));
        assert!(s.error_details[0].contains("SMU00001_20260831_220000.wav"));
        assert!(s.error_details[0].contains("PCM entier"));
        assert_eq!(names(&out), ["SMU00001_20260831_230000_000.wav"]);
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn fnv1a_64_reference_values() {
        assert_eq!(fnv1a_64(b""), 0xcbf29ce484222325);
        assert_eq!(fnv1a_64(b"a"), 0xaf63dc4c8601ec8c);
        assert_eq!(fnv1a_64(b"foobar"), 0x85944171f73967e8);
    }
}
