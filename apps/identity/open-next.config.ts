import { defineCloudflareConfig } from "@opennextjs/cloudflare";

// No incremental cache: every Identity page is dynamic and sent with Cache-Control: no-store.
export default defineCloudflareConfig();
