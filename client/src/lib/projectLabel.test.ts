import { afterEach, describe, expect, it } from "vitest";
import { projectLabel } from "./projectLabel";
import { setLocale } from "../i18n/strings";

afterEach(() => setLocale("zh-CN"));

describe("projectLabel", () => {
  it("maps the backend default project id to 默认", () => {
    expect(projectLabel("default")).toBe("默认");
    expect(projectLabel("DEFAULT")).toBe("默认");
    expect(projectLabel("  default  ")).toBe("默认");
    expect(projectLabel("")).toBe("默认");
    expect(projectLabel(null)).toBe("默认");
    expect(projectLabel(undefined)).toBe("默认");
  });

  it("keeps custom project names untouched", () => {
    expect(projectLabel("工作")).toBe("工作");
    expect(projectLabel("my-project")).toBe("my-project");
  });

  it("uses Default in the English locale", () => {
    setLocale("en-US");
    expect(projectLabel("default")).toBe("Default");
  });
});
