import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App.jsx";
import { JOB, mockFetch } from "./test/mockFetch.js";

const OVERVIEW = { jobs: { queued: 2 }, applications: { filled: 1 }, outcomes: {}, waiting: 2, ready: 1, questions: 3, runs_active: 1, jobs_active: 1, read_only: false };

beforeEach(() => {
  history.replaceState(null, "", "/");
});
// The Overview now repeats some destinations as rows; the main navigation is addressed explicitly.
const mainNav = () => within(screen.getByRole("navigation", { name: "Main" }));

test("the header shows the tabs with their counts and the overview shows what is running", async () => {
  mockFetch({ "/api/overview": OVERVIEW, "/api/config": { read_only: false, novnc: "" }, "/api/pipeline": [JOB] });
  render(<App />);
  expect(await screen.findByText("Robotics Engineer")).toBeInTheDocument();
  expect(mainNav().getByRole("link", { name: /Questions/ })).toHaveTextContent("3");
  expect(mainNav().getByRole("link", { name: /Review/ })).toHaveTextContent("2");
  expect(screen.queryByRole("link", { name: "Start a run" })).toBeNull();                 // the start form lives on the Queue page now
  expect(screen.getByText(/live/)).toBeInTheDocument();
});

test("a read-only dashboard shows the queue without the start form or delete buttons", async () => {
  history.replaceState(null, "", "/queue");
  mockFetch({ "/api/overview": { ...OVERVIEW, read_only: true }, "/api/config": { read_only: true, novnc: "" }, "/api/pipeline": [],
    "/api/queue": [{ id: 1, company: "Acme", title: "Dev", status: "queued", has_application: false, updated_at: "2026-11-17T09:00:00Z" }] });
  render(<App />);
  expect(await screen.findByText("Acme")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Delete/ })).toBeNull();
  expect(screen.queryByPlaceholderText(/One per line/)).toBeNull();
  expect(screen.queryByRole("link", { name: "Start a run" })).toBeNull();
});

test("the old /start address opens the Queue page", async () => {
  history.replaceState(null, "", "/start");
  mockFetch({ "/api/overview": OVERVIEW, "/api/config": { read_only: false, novnc: "" }, "/api/pipeline": [], "/api/queue": [] });
  render(<App />);
  expect(await screen.findByPlaceholderText(/One per line/)).toBeInTheDocument();
  expect(mainNav().getByRole("link", { name: "Queue" })).toHaveAttribute("aria-current", "page");
  expect(location.pathname).toBe("/queue");
});

test("tabs switch the view", async () => {
  mockFetch({ "/api/overview": OVERVIEW, "/api/config": { read_only: false, novnc: "" }, "/api/pipeline": [JOB], "/api/queue": [{ id: 1, company: "Acme", title: "Dev", status: "queued", role_id: "swe", match_score: 0.9, notes: "", updated_at: "2026-11-17T09:00:00Z" }] });
  render(<App />);
  await userEvent.click(await screen.findByRole("navigation", { name: "Main" }).then((n) => within(n).getByRole("link", { name: "Queue" })));
  expect(await screen.findByText("Acme")).toBeInTheDocument();
  expect(location.pathname).toBe("/queue");
  expect(location.hash).toBe("");
  expect(mainNav().getByRole("link", { name: /Jobs/ })).toHaveAttribute("href", "/jobs");
  await userEvent.type(screen.getByPlaceholderText(/Filter by company/), "zzz");
  await waitFor(() => expect(screen.queryByText("Acme")).toBeNull());
});

test("a direct page URL renders the selected view and browser history changes it", async () => {
  history.replaceState(null, "", "/jobs");
  mockFetch({ "/api/overview": OVERVIEW, "/api/config": { read_only: false, novnc: "" }, "/api/pipeline": [] });
  render(<App />);
  expect(await screen.findByText("No jobs in this view yet.")).toBeInTheDocument();
  expect(mainNav().getByRole("link", { name: /Jobs/ })).toHaveAttribute("aria-current", "page");
  await userEvent.click(mainNav().getByRole("link", { name: /Questions/ }));
  expect(location.pathname).toBe("/questions");
  history.back();
  await waitFor(() => expect(mainNav().getByRole("link", { name: /Jobs/ })).toHaveAttribute("aria-current", "page"));
  expect(location.pathname).toBe("/jobs");
});

test("an old hash bookmark is replaced with a real path", async () => {
  history.replaceState(null, "", "/#jobs");
  mockFetch({ "/api/overview": OVERVIEW, "/api/config": { read_only: false, novnc: "" }, "/api/pipeline": [] });
  render(<App />);
  expect(await screen.findByText("No jobs in this view yet.")).toBeInTheDocument();
  expect(location.pathname).toBe("/jobs");
  expect(location.hash).toBe("");
});

test("a 401 shows how to sign in", async () => {
  mockFetch({ "/api/overview": { __status: 401 }, "/api/config": { __status: 401 } });
  render(<App />);
  expect(await screen.findByText(/Signed out/)).toBeInTheDocument();
});

test("the page has a skip link, a labelled main navigation and one current page, with no tab roles", async () => {
  history.replaceState(null, "", "/runs");
  mockFetch({ "/api/overview": OVERVIEW, "/api/config": { read_only: false, novnc: "" }, "/api/runs": [] });
  render(<App />);
  const nav = await screen.findByRole("navigation", { name: "Main" });
  expect(within(nav).getAllByRole("link")).toHaveLength(8);
  expect(within(nav).getAllByRole("link").filter((a) => a.getAttribute("aria-current") === "page").map((a) => a.textContent)).toEqual(["Runs"]);
  expect(screen.queryByRole("tab")).toBeNull(); expect(screen.queryByRole("tablist")).toBeNull();
  const skip = screen.getByRole("link", { name: "Skip to content" });
  expect(skip).toHaveAttribute("href", "#main");
  await userEvent.click(skip);
  expect(document.activeElement).toBe(screen.getByRole("main"));
  expect(screen.getByRole("banner")).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Agent status" })).toBeInTheDocument();
});

test("waiting questions and reviews are announced politely in words, and nothing is announced when nothing waits", async () => {
  mockFetch({ "/api/overview": OVERVIEW, "/api/config": { read_only: false, novnc: "" }, "/api/pipeline": [JOB] });
  const view = render(<App />);
  const status = await screen.findByText("3 requests waiting, 2 reviews waiting");
  expect(status).toHaveClass("sr-only");
  view.unmount();
  mockFetch({ "/api/overview": { ...OVERVIEW, questions: 1, waiting: 0 }, "/api/config": { read_only: false, novnc: "" }, "/api/pipeline": [] });
  render(<App />);
  expect(await screen.findByText("1 request waiting")).toBeInTheDocument();
});
