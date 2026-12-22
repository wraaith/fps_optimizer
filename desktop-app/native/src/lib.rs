use pyo3::prelude::*;

mod stats;
mod telemetry;
mod win_native;

#[pymodule]
fn fps_optimizer_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    // Telemetry
    m.add_class::<telemetry::FrameBuffer>()?;
    m.add_class::<telemetry::PresentMonHeaderMap>()?;
    m.add_function(wrap_pyfunction!(telemetry::percentiles, m)?)?;
    m.add_function(wrap_pyfunction!(telemetry::normalise_header, m)?)?;
    m.add_function(wrap_pyfunction!(telemetry::parse_float, m)?)?;

    // Windows native OS APIs
    m.add_function(wrap_pyfunction!(win_native::enable_privilege, m)?)?;
    m.add_function(wrap_pyfunction!(win_native::clear_standby_memory, m)?)?;
    m.add_function(wrap_pyfunction!(win_native::trim_process_working_set, m)?)?;
    m.add_function(wrap_pyfunction!(win_native::trim_working_sets_batch, m)?)?;
    m.add_function(wrap_pyfunction!(win_native::time_begin_period, m)?)?;
    m.add_function(wrap_pyfunction!(win_native::time_end_period, m)?)?;

    // Lightweight stats (replaces NumPy in ai_engine.py)
    m.add_function(wrap_pyfunction!(stats::compute_mean_std, m)?)?;
    m.add_function(wrap_pyfunction!(stats::max_z_score, m)?)?;

    Ok(())
}
