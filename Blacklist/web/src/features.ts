/**
 * Feature flags, read from the Vite env at build time (see .env.example).
 *
 * Hiding is rendering only: the API endpoints behind a hidden screen still
 * exist and still enforce their own roles.
 */

/**
 * The Runs screen, its nav link, and the run filter on the review queue.
 * Off unless VITE_FEATURE_RUNS=1. While off, the queue always shows all runs.
 */
export const FEATURE_RUNS = import.meta.env.VITE_FEATURE_RUNS === "1";

/**
 * Bulk Pass on low-score Blacklist matches as well as Bluelist ones. On
 * unless VITE_FEATURE_BULK_PASS_BLACKLIST=0. The server decides too, from
 * NAMEMATCH_BULK_PASS_BLACKLIST: with that off, Blacklist matches sent are
 * skipped whatever this says.
 */
export const FEATURE_BULK_PASS_BLACKLIST =
  import.meta.env.VITE_FEATURE_BULK_PASS_BLACKLIST !== "0";
