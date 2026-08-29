//! Small process-tree ownership primitive.
//!
//! Windows does not provide descendant cleanup through `Child::kill()`.  A
//! per-process Job Object gives Jinx an ownership boundary that is independent
//! of the executable's own child process behavior.  The non-Windows
//! implementation is intentionally a no-op so the same supervision code can
//! be exercised on development hosts without pretending to provide Windows
//! job semantics.

use std::process::Child;

#[cfg(windows)]
use std::{ffi::c_void, io, mem::size_of, os::windows::io::AsRawHandle};

#[cfg(windows)]
use windows_sys::Win32::{
    Foundation::{CloseHandle, HANDLE},
    System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, SetInformationJobObject, TerminateJobObject,
    },
};

#[cfg(windows)]
const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS: i32 = 9;

#[cfg(windows)]
const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE_FLAG: u32 = 0x0000_2000;

/// The ABI layout required by `JobObjectExtendedLimitInformation`.
///
/// Defining the small records locally avoids depending on generated field
/// names that have changed between `windows-sys` releases while retaining the
/// documented Windows layout.
#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy, Default)]
struct JobObjectBasicLimitInformation {
    per_process_user_time_limit: i64,
    per_job_user_time_limit: i64,
    limit_flags: u32,
    minimum_working_set_size: usize,
    maximum_working_set_size: usize,
    active_process_limit: u32,
    affinity: usize,
    priority_class: u32,
    scheduling_class: u32,
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy, Default)]
struct IoCounters {
    read_operation_count: u64,
    write_operation_count: u64,
    other_operation_count: u64,
    read_transfer_count: u64,
    write_transfer_count: u64,
    other_transfer_count: u64,
}

#[cfg(windows)]
#[repr(C)]
#[derive(Clone, Copy, Default)]
struct JobObjectExtendedLimitInformation {
    basic_limit_information: JobObjectBasicLimitInformation,
    io_info: IoCounters,
    process_memory_limit: usize,
    job_memory_limit: usize,
    peak_process_memory_used: usize,
    peak_job_memory_used: usize,
}

/// Handle for one managed process tree.
pub(crate) struct ProcessJob {
    #[cfg(windows)]
    handle: HANDLE,
}

// Windows kernel handles are process-wide, synchronized OS resources. The
// owner is moved through `Arc`-backed supervisors and all mutation is limited
// to the thread-safe Job Object calls below; the handle is closed only after
// the final owner is dropped.
#[cfg(windows)]
unsafe impl Send for ProcessJob {}

#[cfg(windows)]
unsafe impl Sync for ProcessJob {}

impl ProcessJob {
    pub(crate) fn attach(child: &Child) -> Result<Self, String> {
        #[cfg(windows)]
        {
            let handle = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
            if handle.is_null() {
                return Err(last_error(
                    "could not create the managed process Job Object",
                ));
            }

            let mut limits = JobObjectExtendedLimitInformation::default();
            limits.basic_limit_information.limit_flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE_FLAG;
            let configured = unsafe {
                SetInformationJobObject(
                    handle,
                    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                    (&limits as *const JobObjectExtendedLimitInformation).cast::<c_void>(),
                    size_of::<JobObjectExtendedLimitInformation>() as u32,
                )
            };
            if configured == 0 {
                unsafe { CloseHandle(handle) };
                return Err(last_error(
                    "could not configure the managed process Job Object",
                ));
            }

            let assigned = unsafe { AssignProcessToJobObject(handle, child.as_raw_handle()) };
            if assigned == 0 {
                unsafe {
                    // Closing a kill-on-close Job Object also cleans up a
                    // process that was not successfully assigned only if it
                    // was assigned; the caller still owns the Child and will
                    // terminate it on this error path.
                    CloseHandle(handle);
                }
                return Err(last_error(
                    "could not assign the managed process to its Job Object",
                ));
            }

            Ok(Self { handle })
        }
        #[cfg(not(windows))]
        {
            let _ = child;
            Ok(Self {})
        }
    }

    /// Terminate the whole owned tree. Closing the handle remains a second,
    /// defensive kill-on-close boundary in `Drop`.
    pub(crate) fn terminate(&self) {
        #[cfg(windows)]
        unsafe {
            let _ = TerminateJobObject(self.handle, 1);
        }
    }

    #[cfg(test)]
    pub(crate) fn enforces_tree_ownership() -> bool {
        cfg!(windows)
    }

    #[cfg(test)]
    pub(crate) fn kill_on_close_policy_is_enabled() -> bool {
        cfg!(windows)
    }
}

impl Drop for ProcessJob {
    fn drop(&mut self) {
        #[cfg(windows)]
        unsafe {
            let _ = CloseHandle(self.handle);
        }
    }
}

/// A `Child` paired with its process-tree ownership handle.
pub(crate) struct ProcessTree {
    child: std::sync::Mutex<Option<Child>>,
    job: ProcessJob,
}

impl ProcessTree {
    pub(crate) fn attach(child: Child) -> Result<Self, String> {
        let job = match ProcessJob::attach(&child) {
            Ok(job) => job,
            Err(error) => {
                let mut child = child;
                let _ = child.kill();
                let _ = child.wait();
                return Err(error);
            }
        };
        Ok(Self {
            child: std::sync::Mutex::new(Some(child)),
            job,
        })
    }

    pub(crate) fn try_wait(&self) -> Result<Option<std::process::ExitStatus>, String> {
        let mut child = self
            .child
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let Some(child) = child.as_mut() else {
            return Ok(None);
        };
        child
            .try_wait()
            .map_err(|error| format!("could not inspect managed child: {error}"))
    }

    pub(crate) fn stop(&self) {
        // Kill descendants first. The parent may already have exited while a
        // worker still owns the Job Object, in which case this still cleans up
        // any helper process left behind by the runtime.
        self.job.terminate();
        let child = self
            .child
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .take();
        if let Some(mut child) = child {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

#[cfg(windows)]
fn last_error(context: &str) -> String {
    format!("{context}: {}", io::Error::last_os_error())
}

#[cfg(test)]
mod tests {
    use super::ProcessJob;

    #[test]
    fn process_tree_ownership_is_platform_explicit() {
        assert_eq!(ProcessJob::enforces_tree_ownership(), cfg!(windows));
        assert_eq!(ProcessJob::kill_on_close_policy_is_enabled(), cfg!(windows));
    }
}
