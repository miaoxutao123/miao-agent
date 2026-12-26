//! Give every started command its own cancellation boundary.
use std::{
    io,
    process::{Child, Command},
};

#[cfg(windows)]
mod platform {
    use super::*;
    use std::os::windows::{
        io::{AsRawHandle, FromRawHandle, OwnedHandle},
        process::{ChildExt, CommandExt},
    };
    use windows_sys::Win32::Security::{
        CreateWellKnownSid, SetTokenInformation, TokenIntegrityLevel, WinLowLabelSid, SID,
        SID_AND_ATTRIBUTES, TOKEN_ADJUST_DEFAULT, TOKEN_MANDATORY_LABEL,
    };
    use windows_sys::Win32::System::{
        JobObjects::{
            AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
            SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        },
        SystemServices::SE_GROUP_INTEGRITY,
        Threading::{OpenProcessToken, ResumeThread, CREATE_NO_WINDOW, CREATE_SUSPENDED},
    };

    // The runner is the sole owner of this non-inheritable job handle. Dropping
    // it also closes descendants left behind after a successful parent exit.
    pub type Tree = OwnedHandle;

    fn lower_integrity(child: &Child) -> io::Result<()> {
        let mut raw = std::ptr::null_mut();
        let mut sid = SID::default();
        let mut size = size_of::<SID>() as u32;
        let target = (&mut sid as *mut SID).cast();
        // SAFETY: all inputs live until the synchronous token update finishes.
        // The low label SID has one subauthority and fits in a SID.
        unsafe {
            if CreateWellKnownSid(WinLowLabelSid, std::ptr::null_mut(), target, &mut size) == 0
                || OpenProcessToken(child.as_raw_handle(), TOKEN_ADJUST_DEFAULT, &mut raw) == 0
            {
                return Err(io::Error::last_os_error());
            }
            let token = OwnedHandle::from_raw_handle(raw);
            let label = TOKEN_MANDATORY_LABEL {
                Label: SID_AND_ATTRIBUTES {
                    Sid: target,
                    Attributes: SE_GROUP_INTEGRITY as u32,
                },
            };
            if SetTokenInformation(
                token.as_raw_handle(),
                TokenIntegrityLevel,
                (&label as *const TOKEN_MANDATORY_LABEL).cast(),
                size_of_val(&label) as u32 + size,
            ) == 0
            {
                return Err(io::Error::last_os_error());
            }
        }
        Ok(())
    }

    pub fn spawn_with_identity(cmd: &mut Command, low: bool) -> io::Result<(Child, Tree)> {
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        // SAFETY: no name or inheritable attributes. Wrap a valid handle once,
        // and pass the matching limits type and size for this information class.
        let tree = unsafe {
            let raw = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if raw.is_null() {
                return Err(io::Error::last_os_error());
            }
            let tree = OwnedHandle::from_raw_handle(raw);
            if SetInformationJobObject(
                raw,
                JobObjectExtendedLimitInformation,
                (&limits as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                size_of_val(&limits) as u32,
            ) == 0
            {
                return Err(io::Error::last_os_error());
            }
            tree
        };

        // Keep the primary thread suspended until even the first grandchild
        // is guaranteed to inherit job membership.
        let mut child = cmd
            .creation_flags(CREATE_NO_WINDOW | CREATE_SUSPENDED)
            .spawn()?;
        if low {
            if let Err(error) = lower_integrity(&child) {
                let _ = child.kill();
                let _ = child.wait();
                return Err(error);
            }
        }
        // SAFETY: both handles are borrowed from live objects throughout the calls.
        unsafe {
            if AssignProcessToJobObject(tree.as_raw_handle(), child.as_raw_handle()) == 0
                || ResumeThread(child.main_thread_handle().as_raw_handle()) == u32::MAX
            {
                let err = io::Error::last_os_error();
                let _ = child.kill();
                let _ = child.wait();
                return Err(err);
            }
        }
        Ok((child, tree))
    }
}

#[cfg(unix)]
mod platform {
    use super::*;
    use std::os::unix::process::CommandExt;

    pub struct Tree(libc::pid_t);

    pub fn spawn_with_identity(cmd: &mut Command, low: bool) -> io::Result<(Child, Tree)> {
        if low {
            return Err(io::ErrorKind::Unsupported.into());
        }
        let child = cmd.process_group(0).spawn()?;
        let group = child.id() as libc::pid_t;
        Ok((child, Tree(group)))
    }

    impl Drop for Tree {
        fn drop(&mut self) {
            // SAFETY: process_group(0) created this group with the child's PID.
            unsafe {
                libc::killpg(self.0, libc::SIGKILL);
            }
        }
    }
}

pub use platform::{spawn_with_identity, Tree};

pub fn spawn(cmd: &mut Command) -> io::Result<(Child, Tree)> {
    spawn_with_identity(cmd, false)
}
