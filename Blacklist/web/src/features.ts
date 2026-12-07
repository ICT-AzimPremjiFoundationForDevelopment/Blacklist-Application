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
 * Bulk Pass on low-score Blacklist matches as well as Greylist ones. On
 * unless VITE_FEATURE_BULK_PASS_BLACKLIST=0. The server decides too, from
 * NAMEMATCH_BULK_PASS_BLACKLIST: with that off, Blacklist matches sent are
 * skipped whatever this says.
 */
export const FEATURE_BULK_PASS_BLACKLIST =
  import.meta.env.VITE_FEATURE_BULK_PASS_BLACKLIST !== "0";

/**
 * The review-round line and "Start a new review round" control under the
 * review queue. Off unless VITE_FEATURE_NEW_ROUND=1: starting a round archives
 * the whole team's queue, so IT does it with `python -m api.cycle` instead
 * (see api/README.md). The API endpoint is unchanged.
 */
export const FEATURE_NEW_ROUND = import.meta.env.VITE_FEATURE_NEW_ROUND === "1";
