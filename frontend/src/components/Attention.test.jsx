import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import Attention from "./Attention.jsx";
import { mockFetch } from "../test/mockFetch.js";

const BASE = { questions: 0, waiting: 0, ready: 0, jobs_active: 0, presence: { available: true }, deferred: 0 };
const STOPPED = (over = {}) => ({ job: "9", title: "Platform Engineer", company: "Acme", state: "blocked", updated: "2026-11-17T09:00:00Z", stages: [
  { id: "apply", label: "Fill the form", status: "blocked" }], ...over });
const rows = () => screen.queryAllByRole("listitem");

test("nothing waiting says so plainly, with what the agent is doing", async () => {
  mockFetch({ "/api/hitl": [], "/api/review": [] });
  const { rerender } = render(<Attention overview={{ ...BASE, jobs_active: 2 }} jobs={[]} />);
  expect(await screen.findByText(/Nothing needs you right now\. The agent is working on 2 jobs\./)).toBeInTheDocument();
  rerender(<Attention overview={BASE} jobs={[]} />);
  expect(await screen.findByText(/Nothing is running either/)).toBeInTheDocument();
  expect(rows()).toHaveLength(0);
});

test("questions and reviews are rows that name the reason in words, link to their page and show how long they have waited", async () => {
  mockFetch({ "/api/hitl": [{ id: "a", created: "2026-11-17T09:00:00Z" }, { id: "b", created: "2026-11-18T09:00:00Z" }], "/api/review": [{ age_hours: 3 }, { age_hours: 7 }] });
  render(<Attention overview={{ ...BASE, questions: 2, waiting: 1, ready: 1 }} jobs={[]} />);
  const list = screen.getByRole("list");
  expect(within(list).getAllByRole("listitem")).toHaveLength(2);
  expect(within(list).getAllByText("Needs you")).toHaveLength(2);                    // the reason is a word, never colour alone
  expect(await screen.findByText("2 questions waiting for your answer")).toBeInTheDocument();
  expect(screen.getByText("1 application waiting for your review")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByText(/Oldest asked \d+ d ago/)).toBeInTheDocument());
  expect(screen.getByText(/1 ready to send · longest wait 7 h/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Answer: 2 questions waiting for your answer" })).toHaveAttribute("href", "/questions");   // the name says what it answers
  expect(screen.getByRole("link", { name: /^Review: 1 application/ })).toHaveAttribute("href", "/review");
});

test("a plain click goes through the app router; modified clicks keep the browser's own behaviour", async () => {
  mockFetch({ "/api/hitl": [{ id: "a", created: "2026-11-17T09:00:00Z" }], "/api/review": [] });
  const onGo = vi.fn();
  render(<Attention overview={{ ...BASE, questions: 1 }} jobs={[]} onGo={onGo} />);
  await userEvent.click(await screen.findByRole("link", { name: /Answer/ }));
  expect(onGo).toHaveBeenCalledWith("questions");
  const keep = (event) => event.preventDefault();                                          // jsdom cannot navigate; the browser would
  document.addEventListener("click", keep);
  fireEvent.click(screen.getByRole("link", { name: /Answer/ }), { ctrlKey: true });          // open in a new tab: the browser's own behaviour
  fireEvent.click(screen.getByRole("link", { name: /Answer/ }), { button: 1 });
  document.removeEventListener("click", keep);
  expect(onGo).toHaveBeenCalledTimes(1);
});

test("stopped jobs are listed with the stage that stopped (three at most, then a count) and running jobs are not", () => {
  mockFetch({ "/api/hitl": [], "/api/review": [] });
  const jobs = [STOPPED({ job: "1" }), STOPPED({ job: "2", title: "Data Engineer", state: "failed" }), STOPPED({ job: "3", state: "stalled" }), STOPPED({ job: "4" }),
    { job: "5", title: "Running One", company: "Acme", state: "running", active: true, stages: [] }];
  render(<Attention overview={{ ...BASE, jobs_active: 1 }} jobs={jobs} />);
  expect(rows()).toHaveLength(4);                                                     // 3 jobs + "1 more stopped jobs"
  expect(screen.getAllByText("Stopped")).toHaveLength(4);
  expect(screen.getByText("Platform Engineer at Acme is stopped")).toBeInTheDocument();
  expect(screen.getByText("Data Engineer at Acme is failed")).toBeInTheDocument();
  expect(screen.getAllByText(/Fill the form/).length).toBeGreaterThan(0);
  expect(screen.getByText("1 more stopped jobs")).toBeInTheDocument();
  expect(screen.queryByText(/Running One/)).toBeNull();
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
});

test("when you are Away the deferred jobs are explained, without a link, and without claiming they need an answer", () => {
  mockFetch({ "/api/hitl": [], "/api/review": [] });
  render(<Attention overview={{ ...BASE, presence: { available: false }, deferred: 2 }} jobs={[]} />);
  expect(screen.getByText("You are away")).toBeInTheDocument();
  expect(screen.getByText("2 jobs waiting at the end of the queue")).toBeInTheDocument();
  expect(screen.getByText("Switch to Available before processing these jobs.")).toBeInTheDocument();   // no promise that a stopped worker restarts
  expect(screen.queryByRole("link")).toBeNull();
});

test("a failing questions or review list never hides the counts the overview already knows", async () => {
  mockFetch({});                                                                     // both lists answer 404
  render(<Attention overview={{ ...BASE, questions: 1, waiting: 2 }} jobs={[]} />);
  expect(await screen.findByText("1 request waiting for you")).toBeInTheDocument();                // not claimed to be answerable by typing
  expect(screen.getByText(/Details are not available right now/)).toBeInTheDocument();
  expect(screen.getByText("2 applications waiting for your review")).toBeInTheDocument();
  expect(screen.queryByText(/Oldest asked/)).toBeNull();
});

test("browser actions are counted apart from questions: nothing claims you can type an answer to Chrome's permission request", async () => {
  mockFetch({ "/api/hitl": [{ id: "a", created: "2026-11-17T09:00:00Z" }, { id: "b", created: "2026-11-17T09:05:00Z", action_only: true }], "/api/review": [] });
  render(<Attention overview={{ ...BASE, questions: 2 }} jobs={[]} />);
  expect(await screen.findByText("1 question waiting for your answer")).toBeInTheDocument();
  expect(screen.getByText("1 browser action waiting for you")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /^Answer: 1 question/ })).toHaveAttribute("href", "/questions");
  expect(screen.getByRole("link", { name: /^Open: 1 browser action/ })).toHaveAttribute("href", "/questions");
  expect(screen.queryByText(/2 questions/)).toBeNull();
});

test("when the request list is empty but the overview counts requests, the count is shown as requests, not answers", async () => {
  mockFetch({ "/api/hitl": [], "/api/review": [] });
  render(<Attention overview={{ ...BASE, questions: 2 }} jobs={[]} />);
  expect(await screen.findByText("2 requests waiting for you")).toBeInTheDocument();
  expect(screen.queryByText(/Details are not available/)).toBeNull();                 // the list loaded: it simply does not list them
});

test("while the job list is loading nothing is declared clear", () => {
  mockFetch({ "/api/hitl": [], "/api/review": [] });
  render(<Attention overview={BASE} jobs={null} />);
  expect(screen.getByText("Checking whether anything needs you…")).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Needs you" })).toHaveAttribute("aria-busy", "true");
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
});

test("a job list that cannot be read is an Unknown row, not an all-clear; a stale one keeps its rows and is flagged", () => {
  mockFetch({ "/api/hitl": [], "/api/review": [] });
  const view = render(<Attention overview={BASE} jobs={null} jobsError={new Error("down")} />);
  expect(screen.getByText("Unknown")).toBeInTheDocument();
  expect(screen.getByText("Stopped jobs could not be checked")).toBeInTheDocument();
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
  view.unmount();
  render(<Attention overview={BASE} jobs={[STOPPED()]} jobsError={new Error("down")} />);
  expect(screen.getByText("Platform Engineer at Acme is stopped")).toBeInTheDocument();
  expect(screen.getByText("The job list may be out of date")).toBeInTheDocument();
});

test("when the overview itself cannot be refreshed the all-clear is qualified", async () => {
  mockFetch({ "/api/hitl": [], "/api/review": [] });
  render(<Attention overview={BASE} jobs={[]} stale />);
  expect(await screen.findByText("Nothing needed you at the last update. Updates are unavailable right now.")).toBeInTheDocument();
  expect(screen.queryByText("Nothing needs you right now.")).toBeNull();
});

test("an invalid, non-finite, negative or future time is left out instead of shown", async () => {
  mockFetch({ "/api/hitl": [{ id: "a", created: "not a date" }, { id: "b", created: "2999-01-01T00:00:00Z" }],
    "/api/review": [{ age_hours: "Infinity" }, { age_hours: -3 }, { age_hours: "abc" }, { age_hours: null }] });
  render(<Attention overview={{ ...BASE, questions: 2, waiting: 1 }} jobs={[STOPPED({ updated: "2999-01-01T00:00:00Z" })]} />);
  expect(await screen.findByText("2 questions waiting for your answer")).toBeInTheDocument();
  expect(screen.queryByText(/Oldest asked/)).toBeNull();
  expect(screen.queryByText(/longest wait/)).toBeNull();
  expect(screen.getByText("Fill the form")).toBeInTheDocument();                       // the stage stays, the invented age does not
  expect(document.body.textContent).not.toMatch(/Infinity|NaN|-\d+ (h|d|min)|undefined|null/);
});

test("a non-Chrome browser action is described generically, never as a Chrome permission", async () => {
  mockFetch({ "/api/hitl": [{ id: "x", created: "2026-11-17T09:00:00Z", action_only: true, kind: "captcha", prompt: "Solve the check in the browser" }], "/api/review": [] });
  render(<Attention overview={{ ...BASE, questions: 1 }} jobs={[]} />);
  expect(await screen.findByText("1 browser action waiting for you")).toBeInTheDocument();
  expect(document.body.textContent).not.toMatch(/Chrome needs|permission/);
});

test("the all-clear waits for the request and review lists, not only the jobs", async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const fetch = vi.fn(async (path) => {
    if (path === "/api/hitl") await gate;
    return { ok: true, status: 200, json: async () => [] };
  });
  vi.stubGlobal("fetch", fetch);
  render(<Attention overview={BASE} jobs={[]} />);
  expect(screen.getByText("Checking whether anything needs you…")).toBeInTheDocument();      // jobs are loaded, requests are not
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
  release();
  expect(await screen.findByText(/Nothing needs you right now/)).toBeInTheDocument();
  vi.unstubAllGlobals();
});

test("a request or review list that fails with nothing loaded is an Unknown row, never an all-clear", async () => {
  mockFetch({ "/api/review": [] });                                                           // /api/hitl answers 404
  render(<Attention overview={BASE} jobs={[]} />);
  expect(await screen.findByText("Waiting requests could not be checked")).toBeInTheDocument();
  expect(screen.getByText("Unknown")).toBeInTheDocument();
  expect(screen.queryByText(/Nothing needs you/)).toBeNull();
  expect(screen.queryByText("Waiting reviews could not be checked")).toBeNull();               // the review list loaded
});
