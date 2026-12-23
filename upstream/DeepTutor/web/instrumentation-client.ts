import { patientLoader } from "@/lib/script-loading";

/** The bundler's own loader; it does not exist in the Turbopack dev server. */
declare let __webpack_chunk_load__: ((id: string | number) => Promise<unknown>) | undefined;

if (typeof __webpack_chunk_load__ === "function") {
  __webpack_chunk_load__ = patientLoader(__webpack_chunk_load__);
}
