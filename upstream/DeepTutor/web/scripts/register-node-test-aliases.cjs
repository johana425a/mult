const Module = require("node:module");
const path = require("node:path");

const webRoot = process.cwd();
const distRoot = path.join(webRoot, "dist", "node-tests");
const originalResolveFilename = Module._resolveFilename;

Module._resolveFilename = function (request, parent, isMain, options) {
  if (typeof request === "string" && request.startsWith("@/")) {
    return originalResolveFilename.call(
      this,
      path.join(distRoot, request.slice(2)),
      parent,
      isMain,
      options,
    );
  }

  try {
    return originalResolveFilename.call(this, request, parent, isMain, options);
  } catch (error) {
    // tsc emits only what lies under the web root. A JSON asset the web app
    // shares with the backend (for example the release feature profile in
    // ../deeptutor/config) stays in the source tree, so resolve the same
    // relative import from the compiled file's source location.
    const parentFile = parent && parent.filename;
    if (
      error &&
      error.code === "MODULE_NOT_FOUND" &&
      typeof request === "string" &&
      request.startsWith(".") &&
      request.endsWith(".json") &&
      typeof parentFile === "string" &&
      parentFile.startsWith(distRoot + path.sep)
    ) {
      const sourceDir = path.join(
        webRoot,
        path.relative(distRoot, path.dirname(parentFile)),
      );
      return originalResolveFilename.call(
        this,
        path.resolve(sourceDir, request),
        parent,
        isMain,
        options,
      );
    }
    throw error;
  }
};
