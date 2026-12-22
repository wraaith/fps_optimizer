use pyo3::prelude::*;
use std::collections::VecDeque;

/// Linear-interpolation percentile matching `numpy.percentile(..., method="linear")`.
fn percentile_sorted(sorted: &[f64], q: f64) -> Option<f64> {
    if sorted.is_empty() || !q.is_finite() {
        return None;
    }
    let n = sorted.len();
    if n == 1 {
        return Some(sorted[0]);
    }
    let clamped = q.clamp(0.0, 100.0);
    let pos = (clamped / 100.0) * (n - 1) as f64;
    let lo = pos.floor() as usize;
    let hi = pos.ceil() as usize;
    if lo == hi {
        Some(sorted[lo])
    } else {
        let frac = pos - lo as f64;
        Some(sorted[lo] + (sorted[hi] - sorted[lo]) * frac)
    }
}

#[inline]
fn round_dp(val: f64, digits: i32) -> f64 {
    let scale = 10_f64.powi(digits);
    (val * scale).round() / scale
}

/// Compute multiple percentiles in a single sort pass.
#[pyfunction]
pub fn percentiles(mut values: Vec<f64>, qs: Vec<f64>) -> Vec<Option<f64>> {
    values.retain(|v| v.is_finite());
    if values.is_empty() {
        return vec![None; qs.len()];
    }
    values.sort_by(|a, b| a.total_cmp(b));
    qs.into_iter().map(|q| percentile_sorted(&values, q)).collect()
}

/// Normalize a PresentMon CSV header for reliable lookup.
#[pyfunction]
pub fn normalise_header(value: &str) -> String {
    value
        .trim()
        .trim_start_matches('\u{feff}')
        .chars()
        .filter(|c| c.is_alphanumeric())
        .flat_map(|c| c.to_lowercase())
        .collect()
}

/// Parse a CSV numeric field safely, stripping common units and separators.
pub fn parse_float_str(value: &str) -> Option<f64> {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return None;
    }

    // Fast path for normal numeric strings without units or commas
    if !trimmed.contains(',')
        && !trimmed.contains('%')
        && !trimmed.contains(" ms")
        && !trimmed.contains(" W")
    {
        if matches!(
            trimmed.to_ascii_lowercase().as_str(),
            "na" | "n/a" | "null" | "none" | "-"
        ) {
            return None;
        }
        return trimmed.parse::<f64>().ok();
    }

    let cleaned = trimmed
        .replace(',', "")
        .replace(" ms", "")
        .replace(" W", "")
        .replace('%', "");
    let cleaned = cleaned.trim();
    if cleaned.is_empty()
        || matches!(
            cleaned.to_ascii_lowercase().as_str(),
            "na" | "n/a" | "null" | "none" | "-"
        )
    {
        return None;
    }
    cleaned.parse::<f64>().ok()
}

#[pyfunction]
#[pyo3(signature = (value=None))]
pub fn parse_float(value: Option<&str>) -> Option<f64> {
    value.and_then(parse_float_str)
}

/// Split a CSV line handling double-quoted fields without allocating per-row dicts.
fn split_csv_fields(line: &str) -> Vec<String> {
    let mut fields = Vec::new();
    let bytes = line.as_bytes();
    let mut i = 0;
    let n = bytes.len();

    while i <= n {
        if i == n {
            if !fields.is_empty() {
                fields.push(String::new());
            }
            break;
        }

        if bytes[i] == b'"' {
            i += 1;
            let mut val = String::new();
            while i < n {
                if bytes[i] == b'"' {
                    if i + 1 < n && bytes[i + 1] == b'"' {
                        val.push('"');
                        i += 2;
                    } else {
                        i += 1;
                        break;
                    }
                } else {
                    let ch = line[i..].chars().next().unwrap();
                    val.push(ch);
                    i += ch.len_utf8();
                }
            }
            fields.push(val.trim().to_string());
            // Advance past comma if present
            while i < n && bytes[i] != b',' {
                i += 1;
            }
            if i < n && bytes[i] == b',' {
                i += 1;
            } else {
                break;
            }
        } else {
            let start = i;
            while i < n && bytes[i] != b',' {
                i += 1;
            }
            fields.push(line[start..i].trim().to_string());
            if i < n && bytes[i] == b',' {
                i += 1;
            } else {
                break;
            }
        }
    }

    fields
}

/// Zero-dict PresentMon CSV parser using precomputed column indices.
#[pyclass]
pub struct PresentMonHeaderMap {
    #[pyo3(get)]
    pub col_count: usize,
    app_idx: Option<usize>,
    pid_idx: Option<usize>,
    ms_between_idx: Option<usize>,
    present_start_idx: Option<usize>,
    cpu_power_idx: Option<usize>,
    gpu_power_idx: Option<usize>,
}

impl PresentMonHeaderMap {
    fn find_index(norm_headers: &[String], candidates: &[&str]) -> Option<usize> {
        for cand in candidates {
            if let Some(pos) = norm_headers.iter().position(|h| h == cand) {
                return Some(pos);
            }
        }
        None
    }
}

type ParsedPresentMonRow = (
    Option<String>,
    Option<u32>,
    Option<f64>,
    Option<f64>,
    Option<f64>,
    Option<f64>,
);

#[pymethods]
impl PresentMonHeaderMap {
    /// Attempt to parse a CSV line as a PresentMon header row.
    /// Returns `None` if the line does not contain required PresentMon columns.
    #[staticmethod]
    pub fn from_line(line: &str) -> Option<Self> {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with("//") {
            return None;
        }
        let raw_fields = split_csv_fields(trimmed);
        if raw_fields.is_empty() {
            return None;
        }
        let norm_headers: Vec<String> = raw_fields.iter().map(|f| normalise_header(f)).collect();
        let has_app = norm_headers.iter().any(|h| h == "application");
        let has_timing = norm_headers
            .iter()
            .any(|h| h == "msbetweenpresents" || h == "msbetweenpresent" || h == "presentstart");
        if !has_app || !has_timing {
            return None;
        }

        Some(Self {
            col_count: norm_headers.len(),
            app_idx: Self::find_index(&norm_headers, &["application", "applicationname", "processname"]),
            pid_idx: Self::find_index(&norm_headers, &["processid"]),
            ms_between_idx: Self::find_index(&norm_headers, &["msbetweenpresents", "msbetweenpresent"]),
            present_start_idx: Self::find_index(&norm_headers, &["presentstarttime", "presentstart", "timeinseconds"]),
            cpu_power_idx: Self::find_index(&norm_headers, &["cpupowerw", "cpupower"]),
            gpu_power_idx: Self::find_index(&norm_headers, &["gpupowerw", "gpupower"]),
        })
    }

    /// Parse a single PresentMon CSV data line into:
    /// `(application, pid, ms_between, present_start, cpu_power_w, gpu_power_w)`.
    pub fn parse_row(&self, line: &str) -> Option<ParsedPresentMonRow> {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with("//") {
            return None;
        }
        let fields = split_csv_fields(trimmed);
        if fields.len() < self.col_count {
            return None;
        }

        let get_str = |idx: Option<usize>| -> Option<&str> {
            let v = fields.get(idx?)?.as_str();
            if v.is_empty() { None } else { Some(v) }
        };

        let app = get_str(self.app_idx).map(|s| s.to_string());
        let pid = get_str(self.pid_idx).and_then(|s| s.parse::<u32>().ok());
        let ms_between = get_str(self.ms_between_idx).and_then(parse_float_str);
        let present_start = get_str(self.present_start_idx).and_then(parse_float_str);
        let cpu_power = get_str(self.cpu_power_idx).and_then(parse_float_str);
        let gpu_power = get_str(self.gpu_power_idx).and_then(parse_float_str);

        Some((app, pid, ms_between, present_start, cpu_power, gpu_power))
    }
}

/// Rolling-window frame timing buffer with O(1) push/prune and exact percentile computation.
#[pyclass]
pub struct FrameBuffer {
    window_seconds: f64,
    min_valid_frames: usize,
    min_elapsed_seconds: f64,
    max_samples: usize,
    samples: VecDeque<(f64, f64)>,
    last_present_start: f64,
    scratch: Vec<f64>,
}

#[pymethods]
impl FrameBuffer {
    #[new]
    #[pyo3(signature = (window_seconds=2.0, min_valid_frames=10, min_elapsed_seconds=0.5, max_samples=600))]
    pub fn new(
        window_seconds: f64,
        min_valid_frames: usize,
        min_elapsed_seconds: f64,
        max_samples: usize,
    ) -> Self {
        let cap = max_samples.max(1);
        Self {
            window_seconds,
            min_valid_frames,
            min_elapsed_seconds,
            max_samples: cap,
            samples: VecDeque::with_capacity(cap),
            last_present_start: 0.0,
            scratch: Vec::with_capacity(cap),
        }
    }

    pub fn reset(&mut self) {
        self.samples.clear();
        self.last_present_start = 0.0;
    }

    pub fn len(&self) -> usize {
        self.samples.len()
    }

    pub fn is_empty(&self) -> bool {
        self.samples.is_empty()
    }

    /// Push a frame sample `(ms_between, present_start)`.
    /// Returns `(accepted, discontinuity_detected)`.
    pub fn push_frame(&mut self, ms_between: f64, present_start: f64) -> (bool, bool) {
        if !ms_between.is_finite() || ms_between <= 0.0 {
            return (false, false);
        }
        if !present_start.is_finite() {
            return (false, false);
        }
        if present_start <= self.last_present_start {
            return (false, false);
        }

        let mut discontinuity = false;
        if present_start - self.last_present_start > self.window_seconds {
            discontinuity = !self.samples.is_empty();
            self.samples.clear();
        }
        self.last_present_start = present_start;

        // Prune stale samples relative to the incoming timestamp
        while let Some(&(ts, _)) = self.samples.front() {
            if present_start - ts > self.window_seconds {
                self.samples.pop_front();
            } else {
                break;
            }
        }

        if self.samples.len() >= self.max_samples {
            self.samples.pop_front();
        }
        self.samples.push_back((present_start, ms_between));
        (true, discontinuity)
    }

    /// Compute `(ready, fps, p50_ms, p95_ms, p99_ms)` using a reusable sort buffer.
    pub fn compute_metrics(&mut self) -> (bool, Option<f64>, Option<f64>, Option<f64>, Option<f64>) {
        if self.samples.len() < self.min_valid_frames {
            return (false, None, None, None, None);
        }

        let first_ts = self.samples.front().unwrap().0;
        let last_ts = self.samples.back().unwrap().0;
        let elapsed = last_ts - first_ts;
        if elapsed < self.min_elapsed_seconds {
            return (false, None, None, None, None);
        }

        let fps = round_dp(self.samples.len() as f64 / elapsed, 1);

        self.scratch.clear();
        self.scratch.extend(self.samples.iter().map(|&(_, ms)| ms));
        self.scratch.sort_by(|a, b| a.total_cmp(b));

        let p50 = percentile_sorted(&self.scratch, 50.0).map(|v| round_dp(v, 2));
        let p95 = percentile_sorted(&self.scratch, 95.0).map(|v| round_dp(v, 2));
        let p99 = percentile_sorted(&self.scratch, 99.0).map(|v| round_dp(v, 2));

        (true, Some(fps), p50, p95, p99)
    }
}
