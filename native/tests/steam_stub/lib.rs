// Minimal offline Steam flat API used by steam_helper.py, never bundled.
#![allow(non_snake_case)]
use std::ffi::c_void;
type Ptr = *mut c_void;
#[no_mangle]
pub extern "C" fn SteamAPI_Init() -> bool {
    true
}
#[no_mangle]
pub extern "C" fn SteamAPI_Shutdown() {
    std::fs::write("shutdown", b"ok").unwrap();
}
#[no_mangle]
pub extern "C" fn SteamAPI_SteamUGC_v020() -> Ptr {
    1 as Ptr
}
#[no_mangle]
pub extern "C" fn SteamAPI_SteamUtils_v010() -> Ptr {
    2 as Ptr
}
#[no_mangle]
pub extern "C" fn SteamAPI_RunCallbacks() {}
#[no_mangle]
pub extern "C" fn SteamAPI_ISteamUGC_GetItemState(_: Ptr, _: u64) -> u32 {
    5
}
#[no_mangle]
pub extern "C" fn SteamAPI_ISteamUGC_DownloadItem(_: Ptr, _: u64, priority: bool) -> bool {
    priority
}
#[no_mangle]
pub extern "C" fn SteamAPI_ISteamUGC_SubscribeItem(_: Ptr, id: u64) -> u64 {
    id
}
#[no_mangle]
pub extern "C" fn SteamAPI_ISteamUGC_UnsubscribeItem(_: Ptr, id: u64) -> u64 {
    id + 1000
}
#[no_mangle]
pub extern "C" fn SteamAPI_ISteamUtils_IsAPICallCompleted(_: Ptr, _: u64, _: *mut bool) -> bool {
    true
}
#[no_mangle]
pub unsafe extern "C" fn SteamAPI_ISteamUtils_GetAPICallResult(
    _: Ptr,
    handle: u64,
    dest: *mut u8,
    size: i32,
    kind: i32,
    _: *mut bool,
) -> bool {
    let expected_size = if cfg!(windows) { 16 } else { 12 };
    if size != expected_size || kind != if handle > 1000 { 1315 } else { 1313 } {
        return false;
    }
    *dest = if handle == 77 { 2 } else { 1 };
    dest.add((size - 8) as usize)
        .cast::<u64>()
        .write_unaligned(handle % 1000);
    true
}
