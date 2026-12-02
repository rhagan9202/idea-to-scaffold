import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The app's build and dev server. The tests have their own settings (vitest.config.ts).
export default defineConfig({
  plugins: [react()],
});
