import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
  ]),
  {
    rules: {
      // 现有页面普遍在 useEffect 里拉数据后 setState；React 19 的这条规则
      // 对「异步加载完成再 setState」的误报较多，降级为 warning，不阻断 CI。
      "react-hooks/set-state-in-effect": "warn",
    },
  },
]);

export default eslintConfig;
