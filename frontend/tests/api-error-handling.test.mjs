import assert from "node:assert/strict";
import net from "node:net";
import test from "node:test";

import {
  ApiError,
  approveInvoice,
  extractInvoiceData,
  extractInvoiceText,
  fetchInvoices,
  getApiBaseUrl,
  getInvoiceFileUrl,
  NETWORK_ERROR_MESSAGE,
  rejectInvoice,
  resolveInvoiceDuplicate,
  updateInvoiceData,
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

test("Phase 5 review API helpers encode URLs and surface backend validation errors", async () => {
  assert.match(getInvoiceFileUrl("inv 1/2"), /\/api\/invoices\/inv%201%2F2\/file$/);

  const originalFetch = globalThis.fetch;
  const requests = [];

  globalThis.fetch = async (url, init) => {
    requests.push({ url, method: init?.method, body: init?.body });
    if (String(url).endsWith("/approve")) {
      return new Response(
        JSON.stringify({
          detail: "Cannot approve invoice with unresolved verification issues.",
        }),
        { status: 400, headers: { "Content-Type": "application/json" } },
      );
    }
    if (String(url).endsWith("/reject")) {
      return new Response(
        JSON.stringify({ detail: "A rejection reason is required." }),
        { status: 400, headers: { "Content-Type": "application/json" } },
      );
    }
    if (String(url).endsWith("/resolve-duplicate")) {
      return new Response(
        JSON.stringify({ invoice: { id: "inv-1" }, review: { invoice_id: "inv-1" } }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response(
      JSON.stringify({
        invoice: { id: "inv-1" },
        data_extraction: { invoice_id: "inv-1" },
        verification: { invoice_id: "inv-1" },
        review: { invoice_id: "inv-1" },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  };

  try {
    await updateInvoiceData("inv-1", {
      vendor_name: "Corner Cafe",
      vendor_address: null,
      vendor_tax_id: null,
      invoice_number: "INV-1",
      invoice_date: null,
      due_date: null,
      currency: "AUD",
      purchase_order_number: null,
      subtotal: "10.00",
      tax_amount: "1.00",
      discount_amount: null,
      shipping_amount: null,
      grand_total: "11.00",
      line_items: [],
    });
    assert.equal(requests[0].method, "PUT");

    await resolveInvoiceDuplicate("inv-1", {
      decision: "not_a_duplicate",
      reason: "Confirmed distinct invoice.",
    });
    assert.equal(requests[1].method, "POST");

    await assert.rejects(
      () => approveInvoice("inv-1"),
      (err) => err instanceof ApiError && err.status === 400 && /unresolved/i.test(err.message),
    );

    await assert.rejects(
      () => rejectInvoice("inv-1", " "),
      (err) => err instanceof ApiError && err.status === 400 && /reason/i.test(err.message),
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("fetchInvoices appends search and verification filter query params", async () => {
  const originalFetch = globalThis.fetch;
  let capturedUrl = "";

  globalThis.fetch = async (url) => {
    capturedUrl = String(url);
    return new Response(JSON.stringify([]), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };

  try {
    await fetchInvoices(undefined, {
      vendor: "Corner Cafe",
      invoiceNumber: "INV-2026",
      verificationStatus: "Potential Duplicate",
    });
    const parsed = new URL(capturedUrl);
    assert.equal(parsed.pathname, "/api/invoices");
    assert.equal(parsed.searchParams.get("vendor"), "Corner Cafe");
    assert.equal(parsed.searchParams.get("invoice_number"), "INV-2026");
    assert.equal(
      parsed.searchParams.get("verification_status"),
      "Potential Duplicate",
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("getApiBaseUrl falls back to Render backend on Vercel hosts when NEXT_PUBLIC_API_URL is unset or loopback", () => {
  const originalWindow = globalThis.window;
  const originalEnv = process.env.NEXT_PUBLIC_API_URL;

  try {
    globalThis.window = {
      location: { hostname: "ai-invoice-f69f.vercel.app" },
    };
    delete process.env.NEXT_PUBLIC_API_URL;
    assert.equal(getApiBaseUrl(), "https://ai-invoice-app-2tyh.onrender.com");

    process.env.NEXT_PUBLIC_API_URL = "http://127.0.0.1:8001";
    assert.equal(getApiBaseUrl(), "https://ai-invoice-app-2tyh.onrender.com");

    process.env.NEXT_PUBLIC_API_URL = "https://custom-api.example.com/";
    assert.equal(getApiBaseUrl(), "https://custom-api.example.com");

    globalThis.window = {
      location: { hostname: "localhost" },
    };
    process.env.NEXT_PUBLIC_API_URL = "http://127.0.0.1:8001";
    assert.equal(getApiBaseUrl(), "http://127.0.0.1:8001");
  } finally {
    if (originalWindow === undefined) {
      delete globalThis.window;
    } else {
      globalThis.window = originalWindow;
    }
    if (originalEnv === undefined) {
      delete process.env.NEXT_PUBLIC_API_URL;
    } else {
      process.env.NEXT_PUBLIC_API_URL = originalEnv;
    }
  }
});
