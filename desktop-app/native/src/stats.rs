use pyo3::prelude::*;

/// Compute column-wise population mean and standard deviation (+ 1e-6 epsilon),
/// matching `numpy.mean(X, axis=0)` and `numpy.std(X, axis=0) + 1e-6`.
#[pyfunction]
pub fn compute_mean_std(matrix: Vec<Vec<f64>>) -> (Vec<f64>, Vec<f64>) {
    if matrix.is_empty() {
        return (Vec::new(), Vec::new());
    }
    let cols = matrix[0].len();
    if cols == 0 {
        return (Vec::new(), Vec::new());
    }
    let rows = matrix.len() as f64;

    let mut means = vec![0.0_f64; cols];
    for row in &matrix {
        for (c, v) in row.iter().enumerate().take(cols) {
            means[c] += *v;
        }
    }
    for m in &mut means {
        *m /= rows;
    }

    let mut vars = vec![0.0_f64; cols];
    for row in &matrix {
        for (c, v) in row.iter().enumerate().take(cols) {
            let diff = *v - means[c];
            vars[c] += diff * diff;
        }
    }

    let stds = vars
        .into_iter()
        .map(|var| (var / rows).sqrt() + 1e-6)
        .collect();

    (means, stds)
}

/// Compute the maximum absolute Z-score across parallel slices.
#[pyfunction]
pub fn max_z_score(values: Vec<f64>, means: Vec<f64>, stds: Vec<f64>) -> f64 {
    let mut max_z = 0.0_f64;
    for ((v, m), s) in values.iter().zip(means.iter()).zip(stds.iter()) {
        if *s == 0.0 {
            continue;
        }
        let z = (v - m).abs() / s;
        if z > max_z {
            max_z = z;
        }
    }
    max_z
}
