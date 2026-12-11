// Published to GitHub Pages at https://phila-urban-future.github.io/phl-council-data/.
// SITE_URL and BASE_PATH override that for local previews or a custom domain.
// Same setup as the Pennsylvania site in phila-urban-future/pa-legislature-data.
import { defineConfig } from "astro/config";
import sitemap from "@astrojs/sitemap";

export default defineConfig({
  site: process.env.SITE_URL ?? "https://phila-urban-future.github.io",
  base: process.env.BASE_PATH ?? "/phl-council-data",
  trailingSlash: "always",
  outDir: process.env.OUT_DIR ?? "./dist",
  // Shared CSS goes in one cached file instead of inline in each of ~27k pages.
  build: { format: "directory", inlineStylesheets: "never" },
  // sitemap-index.xml lists every page, so search engines find all ~27k bill pages.
  integrations: [sitemap()],
});
