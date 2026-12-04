// Branding lives in one place so the (provisional) product name is easy to change.
// The server's ORS_APP_NAME is shown when available; this is the fallback.
export const BRAND = {
  name: "Open Research Studio",
  short: "ORS",
  /** Two-line wordmark in the sidebar. Keep in step with `name`. */
  wordmark: ["Open Research", "Studio"] as [string, string],
  tagline: "Understand published research. Explore your own data. Show your work.",
};

export const OFFERINGS = {
  paper: {
    key: "paper" as const,
    name: "Understand & Reproduce a Paper",
    short: "Paper",
    verb: "Understand & reproduce",
    path: "/papers",
  },
  dataset: {
    key: "dataset" as const,
    name: "Explore a Dataset",
    short: "Dataset",
    verb: "Explore",
    path: "/datasets",
  },
};
