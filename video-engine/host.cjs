// The workbench owns this pipe. Exit even after an unexpected parent crash.
process.stdin.resume();
process.stdin.once("end", () => process.exit(0));
process.stdin.once("error", () => process.exit(1));
require("./server.js");
