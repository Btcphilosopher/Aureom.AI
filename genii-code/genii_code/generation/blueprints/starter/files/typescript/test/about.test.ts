import assert from "node:assert/strict";
import { test } from "node:test";
import { about } from "../src/about.js";

test("about names the project", () => {
  assert.equal(about(), "@{dist} 0.1.0");
});
