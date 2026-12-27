import { t } from "../i18n/strings";

/**
 * 项目显示名：后端默认项目 id 是字面量 "default"，界面统一显示为「默认」
 * （英文界面为 Default），空值同样按默认项目展示。
 */
export function projectLabel(name?: string | null): string {
  const raw = (name ?? "").trim();
  if (!raw || raw.toLowerCase() === "default") return t("project.default");
  return raw;
}
