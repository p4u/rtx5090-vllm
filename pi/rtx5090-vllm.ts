// pi provider for an rtx5090-vllm server: the model list, limits and flags come from its
// /v1/models (connect.enrich_models), so models.json never needs editing.
// Config: RTX5090_VLLM_URL + RTX5090_VLLM_API_KEY, else ~/.pi/agent/rtx5090-vllm.json
// ({"url", "apiKey"}), which `/rtx5090-vllm <url> <token>` writes.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { chmodSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";

const PROVIDER = "rtx5090-vllm";
const CONFIG = join(homedir(), ".pi", "agent", "rtx5090-vllm.json");

type Config = { url: string; apiKey: string };
type Listing = {
	data?: Array<{ id: string; pi?: Record<string, any> }>;
	pi_provider?: { api?: string; compat?: Record<string, unknown> };
};

function loadConfig(): Config | null {
	const url = process.env.RTX5090_VLLM_URL;
	const apiKey = process.env.RTX5090_VLLM_API_KEY;
	if (url && apiKey) return { url, apiKey };
	try {
		const c = JSON.parse(readFileSync(CONFIG, "utf8"));
		if (typeof c.url === "string" && typeof c.apiKey === "string") return c;
	} catch {}
	return null;
}

function saveConfig(c: Config): void {
	mkdirSync(dirname(CONFIG), { recursive: true });
	writeFileSync(CONFIG, JSON.stringify(c, null, 2) + "\n", { mode: 0o600 });
	chmodSync(CONFIG, 0o600);
}

// Accepts https://host, https://host/ or https://host/v1.
export const apiBase = (url: string) => url.trim().replace(/\/+$/, "").replace(/\/v1$/, "") + "/v1";

export function toProvider(c: Config, listing: Listing) {
	const prov = listing.pi_provider ?? {};
	const models = (listing.data ?? [])
		.filter((e) => e.pi)
		.map((e) => {
			const m = { ...e.pi! };
			// pi 0.80 has no provider-level compat here: fold it into every model.
			if (prov.compat || m.compat) m.compat = { ...prov.compat, ...m.compat };
			m.cost ??= { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
			return m;
		});
	return {
		name: "rtx5090-vllm",
		baseUrl: apiBase(c.url),
		apiKey: c.apiKey,
		api: (prov.api ?? "openai-completions") as any,
		models: models as any,
	};
}

async function refresh(pi: ExtensionAPI, c: Config): Promise<number> {
	const r = await fetch(apiBase(c.url) + "/models", {
		headers: { Authorization: `Bearer ${c.apiKey}` },
		signal: AbortSignal.timeout(10_000),
	});
	if (!r.ok) throw new Error(`GET ${apiBase(c.url)}/models: HTTP ${r.status}`);
	const provider = toProvider(c, (await r.json()) as Listing);
	pi.registerProvider(PROVIDER, provider);
	return provider.models.length;
}

export default async function (pi: ExtensionAPI) {
	pi.registerCommand(PROVIDER, {
		description: "Reload the rtx5090-vllm model list; with `<url> <token>`, save them first",
		handler: async (args, ctx) => {
			const [url, apiKey] = args.trim().split(/\s+/).filter(Boolean);
			if (url && apiKey) saveConfig({ url, apiKey });
			else if (url) return ctx.ui.notify("usage: /rtx5090-vllm [<url> <token>]", "warning");
			const c = loadConfig();
			if (!c) return ctx.ui.notify("rtx5090-vllm: not configured — /rtx5090-vllm <url> <token>", "warning");
			try {
				const n = await refresh(pi, c);
				ctx.ui.notify(`rtx5090-vllm: ${n} model(s) from ${apiBase(c.url)}`, "info");
			} catch (e) {
				ctx.ui.notify(`rtx5090-vllm: ${(e as Error).message}`, "error");
			}
		},
	});
	const c = loadConfig();
	if (!c) return;
	try {
		await refresh(pi, c);
	} catch (e) {
		// Unreachable server: pi still starts; /rtx5090-vllm retries.
		console.error(`rtx5090-vllm: ${(e as Error).message}`);
	}
}
