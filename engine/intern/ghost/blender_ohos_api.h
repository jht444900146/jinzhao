// SPDX-License-Identifier: GPL-2.0-or-later
// Reconstructed interface for this frontend and core only. No 0.3.7 ABI claim.
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
int Blender_Init(int, const char**);
void Blender_Step(void);
int Blender_IsRunning(void);
void Blender_Exit(void);
void Blender_SetNativeWindow(void*, uint32_t, uint32_t);
void Blender_OnPointerEvent(int kind, int button, float x, float y);
void Blender_OnSurfaceResize(uint32_t, uint32_t);
void Blender_OnKeyEvent(int action, int keyCode, int metaState);
void Blender_SetSubWindowHooks(void (*)(int, int, int, const char *), void (*)(int));
void Blender_OnSubWindowSurfaceReady(int, void *, uint32_t, uint32_t);
void Blender_OnFocusLost(int);
void Blender_OnSubWindowClosed(int);
void Blender_OnPointerEventW(int, int, int, float, float);
void Blender_OnKeyEventW(int, int, int, int);
void Blender_OnSurfaceResizeW(int, uint32_t, uint32_t);
/* Optional. Call only during engine lifetime with the active surface token.
 * 96..384 = window DPI, 0 = restore default display. 1 accepted, 0 rejected. */
int Blender_OnWindowDpiHint(int window_id, void *native_window, int dpi);
#ifdef __cplusplus
}
#endif
