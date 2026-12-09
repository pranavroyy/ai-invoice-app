import assert from "node:assert/strict";
import net from "node:net";
import test from "node:test";

import {
  ApiError,
  extractInvoiceData,
  extractInvoiceText,
  fetchInvoices,
  NETWORK_ERROR_MESSAGE,
  uploadInvoice,
  verifyInvoice,
} from "../src/lib/api.ts";

function getUnusedPort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      if (!address || typeof address === "string") {
        server.close(() => reject(new Error("Could not resolve free port")));
        return;
      }
      const { port } = address;
      server.close(() => resolve(port));
    });
    server.on("error", reject);
  });
}

class MockXHR {
  static handler = null;

  status = 0;
  responseText = "";
  upload = { onprogress: null };
  onload = null;
  onerror = null;
  ontimeout = null;
  method = "";
  url = "";
  body = null;

  open(method, url) {
    this.method = method;
    this.url = url;
  }

  setRequestHeader() {}

  send(body) {
    this.body = body;
    if (MockXHR.handler) {
      MockXHR.handler(this);
    }
  }
}

test("fetchInvoices maps network failure (Failed to fetch) to friendly ApiError", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => {
    throw new TypeError("Failed to fetch");
  };

  try {
    await assert.rejects(
      () => fetchInvoices(),
      (err) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.kind, "network");
        assert.equal(err.status, undefined);
        assert.equal(err.message, NETWORK_ERROR_MESSAGE);
        return true;
      },
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("fetchInvoices returns friendly network error when hitting an offline localhost port", async () => {
  const unusedPort = await getUnusedPort();
  const originalFetch = globalThis.fetch;

  globalThis.fetch = (_input, init) =>
    originalFetch(`http://127.0.0.1:${unusedPort}/api/invoices`, init);

  try {
    await assert.rejects(
      () => fetchInvoices(),
      (err) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.kind, "network");
        assert.equal(err.message, NETWORK_ERROR_MESSAGE);
        return true;
      },
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("uploadInvoice maps XHR network error (backend offline) to friendly ApiError", async () => {
  const originalXHR = globalThis.XMLHttpRequest;
  globalThis.XMLHttpRequest = MockXHR;

  MockXHR.handler = (xhr) => {
    xhr.upload.onprogress?.({ lengthComputable: true, loaded: 5, total: 10 });
    xhr.onerror?.();
  };

  try {
    const file = new File([new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d])], "invoice.pdf", {
      type: "application/pdf",
    });

    await assert.rejects(
      () => uploadInvoice(file),
      (err) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.kind, "network");
        assert.equal(err.message, NETWORK_ERROR_MESSAGE);
        return true;
      },
    );
  } finally {
    MockXHR.handler = null;
    globalThis.XMLHttpRequest = originalXHR;
  }
});

test("uploadInvoice surfaces safe backend detail on HTTP 400 invalid-file error", async () => {
  const originalXHR = globalThis.XMLHttpRequest;
  globalThis.XMLHttpRequest = MockXHR;

  const backendDetail =
    "Unsupported file contents. File signature does not match PDF, JPG, JPEG, or PNG.";

  MockXHR.handler = (xhr) => {
    xhr.status = 400;
    xhr.responseText = JSON.stringify({ detail: backendDetail });
    xhr.onload?.();
  };

  try {
    const file = new File([new Uint8Array([0x50, 0x4b, 0x03, 0x04])], "slides.pdf", {
      type: "application/pdf",
    });

    await assert.rejects(
      () => uploadInvoice(file),
      (err) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.kind, "http");
        assert.equal(err.status, 400);
        assert.equal(err.message, backendDetail);
        return true;
      },
    );
  } finally {
    MockXHR.handler = null;
    globalThis.XMLHttpRequest = originalXHR;
  }
});

test("uploadInvoice hides unsafe HTTP 500 HTML/traceback bodies behind a generic message", async () => {
  const originalXHR = globalThis.XMLHttpRequest;
  globalThis.XMLHttpRequest = MockXHR;

  MockXHR.handler = (xhr) => {
    xhr.status = 500;
    xhr.responseText = "<html><body>Traceback (most recent call last)...</body></html>";
    xhr.onload?.();
  };

  try {
    const file = new File([new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d])], "invoice.pdf", {
      type: "application/pdf",
    });

    await assert.rejects(
      () => uploadInvoice(file),
      (err) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.kind, "http");
        assert.equal(err.status, 500);
        assert.equal(
          err.message,
          "The server encountered an error while processing your request. Please try again.",
        );
        return true;
      },
    );
  } finally {
    MockXHR.handler = null;
    globalThis.XMLHttpRequest = originalXHR;
  }
});

test("extractInvoiceText surfaces 503 missing-tesseract detail and handles network offline", async () => {
  const originalFetch = globalThis.fetch;

  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({ detail: "Tesseract OCR executable was not found." }),
      { status: 503, headers: { "Content-Type": "application/json" } },
    );

  try {
    await assert.rejects(
      () => extractInvoiceText("inv-123"),
      (err) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.kind, "http");
        assert.equal(err.status, 503);
        assert.equal(err.message, "Tesseract OCR executable was not found.");
        return true;
      },
    );

    globalThis.fetch = async () => {
      throw new TypeError("Failed to fetch");
    };

    await assert.rejects(
      () => extractInvoiceText("inv-123"),
      (err) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.kind, "network");
        assert.equal(err.message, NETWORK_ERROR_MESSAGE);
        return true;
      },
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("extractInvoiceData surfaces 400 extract-text-first and 429 rate-limit errors", async () => {
  const originalFetch = globalThis.fetch;

  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({
        detail:
          "Text extraction has not been performed for this invoice. Please extract text first.",
      }),
      { status: 400, headers: { "Content-Type": "application/json" } },
    );

  try {
    await assert.rejects(
      () => extractInvoiceData("inv-123"),
      (err) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.kind, "http");
        assert.equal(err.status, 400);
        assert.match(err.message, /extract text first/i);
        return true;
      },
    );

    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({
          detail: "Gemini API rate limit exceeded. Please wait a moment and try again.",
        }),
        { status: 429, headers: { "Content-Type": "application/json" } },
      );

    await assert.rejects(
      () => extractInvoiceData("inv-123"),
      (err) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.kind, "http");
        assert.equal(err.status, 429);
        assert.match(err.message, /rate limit/i);
        return true;
      },
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("verifyInvoice surfaces 400 extract-data-first and handles network offline", async () => {
  const originalFetch = globalThis.fetch;

  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({
        detail:
          "Structured invoice data extraction has not been performed for this invoice. Please extract invoice data first.",
      }),
      { status: 400, headers: { "Content-Type": "application/json" } },
    );

  try {
    await assert.rejects(
      () => verifyInvoice("inv-123"),
      (err) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.kind, "http");
        assert.equal(err.status, 400);
        assert.match(err.message, /extract invoice data first/i);
        return true;
      },
    );

    globalThis.fetch = async () => {
      throw new TypeError("Failed to fetch");
    };

    await assert.rejects(
      () => verifyInvoice("inv-123"),
      (err) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.kind, "network");
        assert.equal(err.message, NETWORK_ERROR_MESSAGE);
        return true;
      },
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});
