import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { applyTheme, storedTheme, THEME_KEY, useTheme } from "./useTheme";

function stubMatchMedia(dark: boolean) {
  Object.defineProperty(window, "matchMedia", { configurable: true, writable: true,
    value: vi.fn(() => ({ matches: dark, addEventListener: vi.fn(), removeEventListener: vi.fn() })) });
}

describe("useTheme", () => {
  const original = window.matchMedia;
  beforeEach(() => { window.localStorage.clear(); document.documentElement.removeAttribute("data-theme"); });
  afterEach(() => { Object.defineProperty(window, "matchMedia", { configurable: true, writable: true, value: original }); });

  it("sets no attribute when nothing is stored, so CSS follows the system", () => {
    stubMatchMedia(true);
    const { result } = renderHook(() => useTheme());
    expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
    expect(result.current.theme).toBe("system");
    expect(result.current.label).toBe("Light theme");
  });

  it("a click stores the theme it switches to and applies it", () => {
    stubMatchMedia(false);
    const { result } = renderHook(() => useTheme());
    expect(result.current.label).toBe("Dark theme");
    act(() => result.current.toggle());
    expect(window.localStorage.getItem(THEME_KEY)).toBe("dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(result.current.label).toBe("Light theme");
  });

  it("a stored value wins over the system setting, including at bootstrap", () => {
    stubMatchMedia(true);
    window.localStorage.setItem(THEME_KEY, "light");
    expect(storedTheme()).toBe("light");
    applyTheme(storedTheme());
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
    const { result } = renderHook(() => useTheme());
    expect(result.current.shown).toBe("light");
    window.localStorage.setItem(THEME_KEY, "nonsense");
    expect(storedTheme()).toBe("system");
  });

  it("is safe without matchMedia", () => {
    Object.defineProperty(window, "matchMedia", { configurable: true, writable: true, value: undefined });
    const { result } = renderHook(() => useTheme());
    expect(result.current.shown).toBe("light");
  });
});
