import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";

// Same rules as the old .eslintrc.json ("next/core-web-vitals"), in the flat
// config format that the ESLint CLI reads. `next lint` was removed in
// Next.js 16, so `npm run lint` runs ESLint directly.
export default defineConfig([
  ...nextVitals,
  // public/ holds static files served as they are; `next lint` never read
  // them either.
  globalIgnores([".next/**", "out/**", "build/**", "next-env.d.ts", "public/**"]),
]);
