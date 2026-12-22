use pyo3::prelude::*;

/// Compute column-wise population mean and standard deviation (+ 1e-6 epsilon),
/// matching `numpy.mean(X, axis=0)` and `numpy.std(X, axis=0) + 1e-6`.
/// Handles ragged matrices and skips non-finite values per column.
#[pyfunction]
pub fn compute_mean_std(matrix: Vec<Vec<f64>>) -> (Vec<f64>, Vec<f64>) {
    let cols = matrix.iter().map(|r| r.len()).max().unwrap_or(0);
    if matrix.is_empty() || cols == 0 {
        return (Vec::new(), Vec::new());
    }

    let mut sums = vec![0.0_f64; cols];
    let mut counts = vec![0_usize; cols];
    for row in &matrix {
        for (c, v) in row.iter().enumerate() {
            if v.is_finite() {
                sums[c] += *v;
                counts[c] += 1;
            }
        }
    }

    let means: Vec<f64> = sums
        .into_iter()
        .zip(counts.iter())
        .map(|(sum, &cnt)| if cnt > 0 { sum / cnt as f64 } else { 0.0 })
        .collect();

    let mut vars = vec![0.0_f64; cols];
    for row in &matrix {
        for (c, v) in row.iter().enumerate() {
            if v.is_finite() {
                let diff = *v - means[c];
                vars[c] += diff * diff;
            }
        }
    }

    let stds = vars
        .into_iter()
        .zip(counts.iter())
        .map(|(var, &cnt)| {
            if cnt > 0 {
                (var / cnt as f64).sqrt() + 1e-6
            } else {
                1.0
            }
        })
        .collect();

    (means, stds)
}

/// Compute the maximum absolute Z-score across aligned finite slices.
#[pyfunction]
pub fn max_z_score(values: Vec<f64>, means: Vec<f64>, stds: Vec<f64>) -> f64 {
    let mut max_z = 0.0_f64;
    for ((v, m), s) in values.iter().zip(means.iter()).zip(stds.iter()) {
        if !v.is_finite() || !m.is_finite() || !s.is_finite() || *s <= 0.0 {
            continue;
        }
        let z = (v - m).abs() / s;
        if z.is_finite() && z > max_z {
            max_z = z;
        }
    }
    max_z
}
