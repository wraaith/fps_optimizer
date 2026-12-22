use pyo3::prelude::*;

#[cfg(windows)]
mod imp {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use std::ptr;

    use windows_sys::Win32::Foundation::{
        CloseHandle, GetLastError, SetLastError, HANDLE, INVALID_HANDLE_VALUE, LUID,
    };
    use windows_sys::Win32::Media::{timeBeginPeriod, timeEndPeriod};
    use windows_sys::Win32::Security::{
        AdjustTokenPrivileges, LookupPrivilegeValueW, LUID_AND_ATTRIBUTES,
        SE_PRIVILEGE_ENABLED, TOKEN_ADJUST_PRIVILEGES, TOKEN_PRIVILEGES, TOKEN_QUERY,
    };
    use windows_sys::Win32::System::ProcessStatus::K32EmptyWorkingSet;
    use windows_sys::Win32::System::Threading::{
        GetCurrentProcess, OpenProcess, OpenProcessToken, PROCESS_QUERY_INFORMATION,
        PROCESS_SET_QUOTA,
    };

    #[link(name = "ntdll")]
    extern "system" {
        fn NtSetSystemInformation(
            system_information_class: i32,
            system_information: *mut std::ffi::c_void,
            system_information_length: u32,
        ) -> i32;
    }

    struct HandleGuard(HANDLE);

    impl HandleGuard {
        fn new(handle: HANDLE) -> Option<Self> {
            if handle.is_null() || handle == INVALID_HANDLE_VALUE {
                None
            } else {
                Some(Self(handle))
            }
        }

        fn raw(&self) -> HANDLE {
            self.0
        }
    }

    impl Drop for HandleGuard {
        fn drop(&mut self) {
            unsafe {
                CloseHandle(self.0);
            }
        }
    }

    fn to_wide_null(s: &str) -> Vec<u16> {
        OsStr::new(s).encode_wide().chain(std::iter::once(0)).collect()
    }

    fn set_privilege(privilege_name: &str, enabled: bool) -> bool {
        let mut raw_token: HANDLE = ptr::null_mut();
        let opened = unsafe {
            OpenProcessToken(
                GetCurrentProcess(),
                TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
                &mut raw_token,
            )
        };
        if opened == 0 {
            return false;
        }
        let Some(token) = HandleGuard::new(raw_token) else {
            return false;
        };

        let mut luid = LUID {
            LowPart: 0,
            HighPart: 0,
        };
        let wide_name = to_wide_null(privilege_name);
        let looked_up = unsafe { LookupPrivilegeValueW(ptr::null(), wide_name.as_ptr(), &mut luid) };
        if looked_up == 0 {
            return false;
        }

        let tp = TOKEN_PRIVILEGES {
            PrivilegeCount: 1,
            Privileges: [LUID_AND_ATTRIBUTES {
                Luid: luid,
                Attributes: if enabled { SE_PRIVILEGE_ENABLED } else { 0 },
            }],
        };

        // AdjustTokenPrivileges returns TRUE even when ERROR_NOT_ALL_ASSIGNED is set.
        unsafe { SetLastError(0) };
        let adjusted = unsafe {
            AdjustTokenPrivileges(
                token.raw(),
                0,
                &tp,
                std::mem::size_of::<TOKEN_PRIVILEGES>() as u32,
                ptr::null_mut(),
                ptr::null_mut(),
            )
        };
        if adjusted == 0 {
            return false;
        }

        unsafe { GetLastError() == 0 }
    }

    pub fn enable_privilege(privilege_name: &str) -> bool {
        set_privilege(privilege_name, true)
    }

    pub fn clear_standby_memory() -> (bool, Option<String>) {
        const SYSTEM_MEMORY_LIST_INFORMATION: i32 = 80;
        const MEMORY_PURGE_STANDBY_LIST: u32 = 4;
        const PRIV: &str = "SeProfileSingleProcessPrivilege";

        if !set_privilege(PRIV, true) {
            return (
                false,
                Some("Failed to enable SeProfileSingleProcessPrivilege. Run as admin.".to_string()),
            );
        }

        let mut command = MEMORY_PURGE_STANDBY_LIST;
        let status = unsafe {
            NtSetSystemInformation(
                SYSTEM_MEMORY_LIST_INFORMATION,
                (&mut command as *mut u32).cast::<std::ffi::c_void>(),
                std::mem::size_of::<u32>() as u32,
            )
        };

        // Disable privilege immediately after use (least privilege hygiene).
        let _ = set_privilege(PRIV, false);

        if status != 0 {
            return (
                false,
                Some(format!(
                    "NtSetSystemInformation returned NTSTATUS 0x{:08X}",
                    status as u32
                )),
            );
        }

        (true, None)
    }

    pub fn trim_process_working_set(pid: u32) -> bool {
        if pid <= 4 {
            return false;
        }
        let access = PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA;
        let raw_proc = unsafe { OpenProcess(access, 0, pid) };
        let Some(proc_handle) = HandleGuard::new(raw_proc) else {
            return false;
        };
        unsafe { K32EmptyWorkingSet(proc_handle.raw()) != 0 }
    }

    pub fn trim_working_sets_batch(pids: Vec<u32>) -> (usize, usize) {
        let mut trimmed = 0usize;
        let mut skipped = 0usize;
        for pid in pids {
            if pid <= 4 {
                skipped += 1;
                continue;
            }
            if trim_process_working_set(pid) {
                trimmed += 1;
            } else {
                skipped += 1;
            }
        }
        (trimmed, skipped)
    }

    pub fn time_begin_period(resolution_ms: u32) -> bool {
        unsafe { timeBeginPeriod(resolution_ms) == 0 }
    }

    pub fn time_end_period(resolution_ms: u32) -> bool {
        unsafe { timeEndPeriod(resolution_ms) == 0 }
    }
}

#[cfg(not(windows))]
mod imp {
    pub fn enable_privilege(_privilege_name: &str) -> bool {
        false
    }

    pub fn clear_standby_memory() -> (bool, Option<String>) {
        (false, Some("Windows-only operation".to_string()))
    }

    pub fn trim_process_working_set(_pid: u32) -> bool {
        false
    }

    pub fn trim_working_sets_batch(pids: Vec<u32>) -> (usize, usize) {
        (0, pids.len())
    }

    pub fn time_begin_period(_resolution_ms: u32) -> bool {
        false
    }

    pub fn time_end_period(_resolution_ms: u32) -> bool {
        false
    }
}

/// Enable a Windows privilege on the current process token.
#[pyfunction]
pub fn enable_privilege(privilege_name: &str) -> bool {
    imp::enable_privilege(privilege_name)
}

/// Purge the Windows standby memory list using `NtSetSystemInformation`.
/// Releases the Python GIL during the blocking syscall.
#[pyfunction]
pub fn clear_standby_memory(py: Python<'_>) -> (bool, Option<String>) {
    py.detach(imp::clear_standby_memory)
}

/// Trim the working set of a single process by PID.
#[pyfunction]
pub fn trim_process_working_set(py: Python<'_>, pid: u32) -> bool {
    py.detach(|| imp::trim_process_working_set(pid))
}

/// Trim working sets for a batch of PIDs in native code with the GIL released.
/// Returns `(trimmed_count, skipped_count)`.
#[pyfunction]
pub fn trim_working_sets_batch(py: Python<'_>, pids: Vec<u32>) -> (usize, usize) {
    py.detach(|| imp::trim_working_sets_batch(pids))
}

/// Request higher Windows multimedia timer resolution (e.g. 1 ms).
#[pyfunction]
#[pyo3(signature = (resolution_ms=1))]
pub fn time_begin_period(resolution_ms: u32) -> bool {
    imp::time_begin_period(resolution_ms)
}

/// Release a previously requested Windows multimedia timer resolution.
#[pyfunction]
#[pyo3(signature = (resolution_ms=1))]
pub fn time_end_period(resolution_ms: u32) -> bool {
    imp::time_end_period(resolution_ms)
}
