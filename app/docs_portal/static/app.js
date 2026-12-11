/* BE-018 Attendance API — OpenAPI-Driven Documentation Portal */
(function () {
  "use strict";

  const CFG = {
    timezone: document.body.dataset.timezone || "Asia/Kolkata",
    authRequired: document.body.dataset.authRequired === "true",
    githubUrl: document.body.dataset.githubUrl || "",
    baseUrl: window.location.origin,
  };

  const state = {
    spec: null,
    endpoints: [],
    schemas: {},
    activeEndpointId: null,
    activeLang: "curl",
    lastHealthOkAt: null,
    healthTimer: null,
    inflightController: null,
    lastResponseText: "",
    lastResponseJson: null,
    rawMode: false,
    searchIndex: [],
    searchSelectedIdx: 0,
  };

  const STATUS_DOCS = [
    { code: "200", title: "OK", kind: "2xx", when: "GET health check or attendance record lookup succeeded.", action: "Parse the JSON response body." },
    { code: "201", title: "Created", kind: "2xx", when: "POST check-in created a new attendance record for today.", action: "Store or display the returned AttendanceRecord." },
    { code: "400", title: "Bad Request", kind: "4xx", when: "Untrusted Host header or malformed Content-Length header.", action: "Verify Host and request headers." },
    { code: "401", title: "Unauthorized", kind: "4xx", when: "ATTENDANCE_API_KEY is enabled and X-API-Key is missing or invalid.", action: "Supply a valid X-API-Key header." },
    { code: "404", title: "Not Found", kind: "4xx", when: "No attendance record exists for the employee and date, or route does not exist.", action: "Verify the employee_id, date, and URL path." },
    { code: "405", title: "Method Not Allowed", kind: "4xx", when: "HTTP method is not supported on the target route.", action: "Use the documented HTTP method." },
    { code: "409", title: "Conflict", kind: "4xx", when: "Employee has already checked in for the current local calendar date.", action: "Treat as already checked in; do not retry." },
    { code: "413", title: "Payload Too Large", kind: "4xx", when: "Request body exceeds the configured byte limit (16 KB default).", action: "Reduce request payload size." },
    { code: "422", title: "Validation Error", kind: "4xx", when: "Invalid employee_id format, invalid date, extra JSON fields, or malformed JSON.", action: "Inspect error.details[].field and type, then fix input." },
    { code: "429", title: "Rate Limit Exceeded", kind: "4xx", when: "Client IP exceeded the per-minute request limit.", action: "Respect the Retry-After response header before retrying." },
    { code: "500", title: "Internal Server Error", kind: "5xx", when: "Unexpected server or unrecoverable storage failure.", action: "Retry with backoff and inspect server logs via X-Request-ID." },
    { code: "503", title: "Service Unavailable", kind: "5xx", when: "SQLite database is temporarily busy or locked.", action: "Respect Retry-After: 1 and retry safely." },
  ];

  // Safe DOM Helpers (never inject untrusted HTML)
  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined) continue;
        if (k === "className") node.className = v;
        else if (k === "textContent") node.textContent = v;
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
        else node.setAttribute(k, String(v));
      }
    }
    if (children !== undefined) {
      const list = Array.isArray(children) ? children : [children];
      for (const c of list) {
        if (c === null || c === undefined) continue;
        node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
      }
    }
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function makeCopyButton(getText, darkSurface) {
    const btn = el("button", {
      type: "button",
      className: darkSurface ? "copy-btn dark-surface" : "copy-btn",
      textContent: "Copy",
    });
    btn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(typeof getText === "function" ? getText() : getText);
        btn.textContent = "Copied";
      } catch {
        btn.textContent = "Failed";
      }
      setTimeout(() => { btn.textContent = "Copy"; }, 1400);
    });
    return btn;
  }

  function makeCodeBlock(title, codeText) {
    const pre = el("pre", {}, [el("code", { textContent: codeText })]);
    const header = el("div", { className: "code-block-header" }, [
      el("span", { textContent: title }),
      makeCopyButton(codeText, true),
    ]);
    return el("div", { className: "code-block" }, [header, pre]);
  }

  function slugifyEndpoint(method, path) {
    return "endpoint-" + (method + "-" + path).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  }

  function resolveRef(obj) {
    if (!obj || typeof obj !== "object") return obj;
    if (obj.$ref && state.spec) {
      const parts = obj.$ref.replace(/^#\//, "").split("/");
      let cur = state.spec;
      for (const p of parts) cur = cur ? cur[p] : null;
      return cur || obj;
    }
    return obj;
  }

  function formatSchemaType(schema) {
    if (!schema) return "any";
    if (schema.$ref) return schema.$ref.split("/").pop();
    if (schema.anyOf) return schema.anyOf.map(formatSchemaType).join(" | ");
    if (schema.type === "array") return `array<${formatSchemaType(schema.items)}>`;
    return schema.format ? `${schema.type} (${schema.format})` : (schema.type || "object");
  }

  function formatConstraints(schema) {
    const s = resolveRef(schema);
    if (!s) return "";
    const parts = [];
    if (s.minLength !== undefined) parts.push(`minLength: ${s.minLength}`);
    if (s.maxLength !== undefined) parts.push(`maxLength: ${s.maxLength}`);
    if (s.pattern) parts.push(`pattern: ${s.pattern}`);
    if (s.format) parts.push(`format: ${s.format}`);
    if (s.default !== undefined) parts.push(`default: ${JSON.stringify(s.default)}`);
    return parts.join(", ");
  }

  function sampleForSchema(schema) {
    const s = resolveRef(schema);
    if (!s) return {};
    if (s.examples && s.examples.length) return s.examples[0];
    if (s.type === "object" && s.properties) {
      const out = {};
      for (const [k, v] of Object.entries(s.properties)) {
        out[k] = k === "employee_id" ? "EMP-001" : sampleForSchema(v);
      }
      return out;
    }
    if (s.type === "array") return [sampleForSchema(s.items)];
    if (s.type === "integer") return 1;
    if (s.type === "string" && s.format === "date") return new Date().toISOString().slice(0, 10);
    if (s.type === "string" && s.format === "date-time") return new Date().toISOString();
    return "string";
  }

  function extractEndpoints(spec) {
    const list = [];
    for (const [path, pathItem] of Object.entries(spec.paths || {})) {
      for (const method of ["get", "post", "put", "patch", "delete"]) {
        if (!pathItem[method]) continue;
        const op = pathItem[method];
        list.push({
          id: slugifyEndpoint(method, path),
          method: method.toUpperCase(),
          path,
          summary: op.summary || `${method.toUpperCase()} ${path}`,
          description: op.description || "",
          tags: op.tags || ["API"],
          parameters: op.parameters || [],
          requestBody: op.requestBody || null,
          responses: op.responses || {},
          security: op.security || null,
        });
      }
    }
    return list;
  }

  // Build Sidebar Navigation
  function renderSidebar(filterText) {
    const container = document.getElementById("sidebar-groups");
    clear(container);
    const q = (filterText || "").trim().toLowerCase();

    const groups = [
      {
        title: "Getting Started",
        items: [
          { id: "overview", label: "Overview" },
          { id: "quick-start", label: "Quick start" },
          { id: "base-url", label: "Base URL" },
          { id: "attendance-rules", label: "Attendance rules" },
          { id: "timezone-handling", label: "Date and timezone handling" },
        ],
      },
      {
        title: "API Reference",
        items: state.endpoints.map((ep) => ({
          id: ep.id,
          label: ep.summary,
          method: ep.method,
          endpointId: ep.id,
          searchExtra: ep.path,
        })),
      },
      {
        title: "Resources",
        items: [
          { id: "status-codes", label: "HTTP status codes" },
          { id: "error-handling", label: "Error handling" },
          { id: "data-schemas", label: "Data schemas" },
          { id: "openapi-spec", label: "OpenAPI specification", href: "/openapi.json", external: true },
          { id: "swagger-ui", label: "Swagger UI", href: "/swagger", external: true },
          { id: "redoc-ui", label: "ReDoc", href: "/redoc", external: true },
        ],
      },
    ];

    for (const grp of groups) {
      const matched = grp.items.filter((it) => {
        if (!q) return true;
        return (
          it.label.toLowerCase().includes(q) ||
          (it.method && it.method.toLowerCase().includes(q)) ||
          (it.searchExtra && it.searchExtra.toLowerCase().includes(q))
        );
      });
      if (!matched.length) continue;

      const listEl = el("ul", { className: "nav-list" });
      for (const item of matched) {
        const link = el("a", {
          className: "nav-link",
          href: item.external ? item.href : `#${item.id}`,
          "data-nav-id": item.id,
          ...(item.external ? { target: "_blank", rel: "noopener noreferrer" } : {}),
        });
        if (item.method) {
          link.appendChild(el("span", { className: `method-badge method-${item.method.toLowerCase()}`, textContent: item.method }));
        }
        link.appendChild(el("span", { className: "nav-link-text", textContent: item.label }));
        if (!item.external) {
          link.addEventListener("click", () => {
            if (item.endpointId) selectEndpoint(item.endpointId);
            closeMobileDrawer();
          });
        }
        listEl.appendChild(el("li", {}, link));
      }

      const chevron = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      chevron.setAttribute("width", "14");
      chevron.setAttribute("height", "14");
      chevron.setAttribute("viewBox", "0 0 24 24");
      chevron.setAttribute("fill", "none");
      chevron.setAttribute("stroke", "currentColor");
      chevron.setAttribute("stroke-width", "2");
      chevron.setAttribute("aria-hidden", "true");
      const poly = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
      poly.setAttribute("points", "6 9 12 15 18 9");
      chevron.appendChild(poly);

      const btn = el("button", { type: "button", className: "nav-group-btn", "aria-expanded": "true" }, [
        el("span", { textContent: grp.title }),
        chevron,
      ]);
      btn.addEventListener("click", () => {
        const expanded = btn.getAttribute("aria-expanded") === "true";
        btn.setAttribute("aria-expanded", String(!expanded));
        listEl.hidden = expanded;
      });

      container.appendChild(el("div", { className: "nav-group" }, [btn, listEl]));
    }
  }

  // Render Schema Table with expandable nested $refs
  function renderSchemaProperties(schema, depth) {
    const resolved = resolveRef(schema);
    if (!resolved) return el("p", { textContent: "No schema properties." });

    if (resolved.type === "array" && resolved.items) {
      return el("div", {}, [
        el("p", { className: "endpoint-desc", textContent: `Array of ${formatSchemaType(resolved.items)}` }),
        renderSchemaProperties(resolved.items, depth + 1),
      ]);
    }

    const props = resolved.properties || {};
    const requiredSet = new Set(resolved.required || []);
    const entries = Object.entries(props);
    if (!entries.length) {
      return el("p", { className: "endpoint-desc", textContent: formatSchemaType(resolved) });
    }

    const tbody = el("tbody");
    for (const [field, rawDef] of entries) {
      const def = resolveRef(rawDef);
      const isReq = requiredSet.has(field);
      const descParts = [];
      if (def.description) descParts.push(def.description);
      const constraints = formatConstraints(def);
      if (constraints) descParts.push(constraints);

      const typeCell = el("td", {}, [el("code", { className: "inline-code", textContent: formatSchemaType(rawDef) })]);
      const descCell = el("td", {}, [
        el("span", { textContent: descParts.join(" · ") || "—" }),
      ]);

      const nestedSchema = def.type === "object" ? def : (def.type === "array" ? resolveRef(def.items) : null);
      if (nestedSchema && nestedSchema.properties && depth < 3) {
        const nestedWrap = el("div", { hidden: "true", style: "margin-top:8px;" });
        nestedWrap.appendChild(renderSchemaProperties(nestedSchema, depth + 1));
        const toggle = el("button", { type: "button", className: "schema-nested-toggle", textContent: "Expand fields" });
        toggle.addEventListener("click", () => {
          const open = !nestedWrap.hidden;
          nestedWrap.hidden = open;
          toggle.textContent = open ? "Expand fields" : "Hide fields";
        });
        descCell.appendChild(el("div", {}, [toggle, nestedWrap]));
      }

      tbody.appendChild(el("tr", {}, [
        el("td", {}, [el("code", { className: "inline-code", textContent: field })]),
        typeCell,
        el("td", {}, [el("span", { className: isReq ? "req-tag" : "opt-tag", textContent: isReq ? "required" : "optional" })]),
        descCell,
      ]));
    }

    return el("div", { className: "table-wrap" }, [
      el("table", { className: "doc-table" }, [
        el("thead", {}, [
          el("tr", {}, [
            el("th", { textContent: "Field" }),
            el("th", { textContent: "Type" }),
            el("th", { textContent: "Required" }),
            el("th", { textContent: "Details & constraints" }),
          ]),
        ]),
        tbody,
      ]),
    ]);
  }

  // Render Main Documentation Content
  function renderDocumentation() {
    const root = document.getElementById("doc-root");
    clear(root);
    const spec = state.spec;
    const version = spec.info?.version || "1.0.0";
    const oasVersion = spec.openapi || "3.1.0";
    document.getElementById("header-version").textContent = `v${version}`;

    // 1. Overview
    const overview = el("section", { className: "doc-section", id: "overview" }, [
      el("h1", { className: "page-title", textContent: "Attendance API" }),
      el("p", { className: "lead", textContent: "BE-018 · REST API — One employee. One check-in. One local calendar day." }),
      el("p", { textContent: spec.info?.description || "" }),
      el("div", { className: "meta-grid" }, [
        el("div", { className: "meta-cell" }, [
          el("div", { className: "meta-label", textContent: "API Version" }),
          el("div", { className: "meta-value" }, [el("code", { textContent: `v${version}` })]),
        ]),
        el("div", { className: "meta-cell" }, [
          el("div", { className: "meta-label", textContent: "OpenAPI Spec" }),
          el("div", { className: "meta-value" }, [el("code", { textContent: oasVersion })]),
        ]),
        el("div", { className: "meta-cell" }, [
          el("div", { className: "meta-label", textContent: "Base URL" }),
          el("div", { className: "meta-value" }, [
            el("code", { textContent: CFG.baseUrl }),
            makeCopyButton(CFG.baseUrl, false),
          ]),
        ]),
        el("div", { className: "meta-cell" }, [
          el("div", { className: "meta-label", textContent: "Configured Timezone" }),
          el("div", { className: "meta-value" }, [el("code", { textContent: CFG.timezone })]),
        ]),
      ]),
    ]);

    // Compact API Reference rows on Overview
    const epList = el("div", { className: "endpoint-list" });
    for (const ep of state.endpoints) {
      const row = el("a", { className: "endpoint-row", href: `#${ep.id}` }, [
        el("div", { className: "endpoint-row-main" }, [
          el("span", { className: `method-badge method-${ep.method.toLowerCase()}`, textContent: ep.method }),
          el("code", { className: "endpoint-path", textContent: ep.path }),
          el("span", { className: "endpoint-desc", textContent: ep.summary }),
        ]),
        el("span", { className: "endpoint-desc", "aria-hidden": "true", textContent: "View" }),
      ]);
      row.addEventListener("click", () => selectEndpoint(ep.id));
      epList.appendChild(row);
    }
    overview.appendChild(el("h3", { className: "section-h3", textContent: "Endpoints" }));
    overview.appendChild(epList);
    root.appendChild(overview);

    // 2. Quick Start
    const todayIso = new Date().toISOString().slice(0, 10);
    const quickStart = el("section", { className: "doc-section", id: "quick-start" }, [
      el("h2", { className: "section-h2", textContent: "Quick start" }),
      el("p", { textContent: "Submit a daily check-in using a synthetic employee identifier such as EMP-001, then retrieve the persisted record by date." }),
      makeCodeBlock("1. Submit employee check-in (POST)", `curl -s -X POST "${CFG.baseUrl}/api/v1/attendance/check-in" \\\n  -H "Content-Type: application/json"${CFG.authRequired ? ' \\\n  -H "X-API-Key: <your-api-key>"' : ""} \\\n  -d '{"employee_id":"EMP-001"}'`),
      makeCodeBlock("2. Retrieve attendance record (GET)", `curl -s "${CFG.baseUrl}/api/v1/attendance/records/EMP-001?date=${todayIso}"${CFG.authRequired ? ' \\\n  -H "X-API-Key: <your-api-key>"' : ""}`),
    ]);
    root.appendChild(quickStart);

    // 3. Base URL
    root.appendChild(el("section", { className: "doc-section", id: "base-url" }, [
      el("h2", { className: "section-h2", textContent: "Base URL" }),
      el("p", { textContent: "All API endpoints are served under the /api/v1 prefix relative to the deployment origin:" }),
      makeCodeBlock("Base Origin", CFG.baseUrl),
      CFG.authRequired
        ? el("div", { className: "callout warn" }, [el("span", { textContent: "Authentication is enabled on this deployment. Include X-API-Key on /api/v1/attendance/* requests." })])
        : el("div", { className: "callout info" }, [el("span", { textContent: "Public assessment mode: attendance endpoints are accessible without an API key. In production mode (ATTENDANCE_ENV=production), X-API-Key is required." })]),
    ]));

    // 4. Attendance Rules
    root.appendChild(el("section", { className: "doc-section", id: "attendance-rules" }, [
      el("h2", { className: "section-h2", textContent: "Attendance rules" }),
      el("div", { className: "table-wrap" }, [
        el("table", { className: "doc-table" }, [
          el("thead", {}, [el("tr", {}, [el("th", { textContent: "Rule" }), el("th", { textContent: "Implemented behavior" })])]),
          el("tbody", {}, [
            el("tr", {}, [el("td", { textContent: "Daily uniqueness" }), el("td", { textContent: "One check-in per employee per local calendar day enforced by SQLite UNIQUE (employee_id, attendance_date)." })]),
            el("tr", {}, [el("td", { textContent: "Duplicate check-in" }), el("td", { textContent: "Repeated check-ins on the same local date return HTTP 409 (DUPLICATE_CHECK_IN) and leave the original record unchanged." })]),
            el("tr", {}, [el("td", { textContent: "Employee ID validation" }), el("td", { textContent: "3–32 characters, starts with A–Z or 0–9, followed by A–Z, 0–9, underscore, or hyphen. Extra JSON fields are rejected (422)." })]),
            el("tr", {}, [el("td", { textContent: "Record retrieval" }), el("td", { textContent: "GET /api/v1/attendance/records/{employee_id}?date=YYYY-MM-DD returns the stored record (200) or 404 ATTENDANCE_NOT_FOUND." })]),
          ]),
        ]),
      ]),
    ]));

    // 5. Date and timezone handling
    root.appendChild(el("section", { className: "doc-section", id: "timezone-handling" }, [
      el("h2", { className: "section-h2", textContent: "Date and timezone handling" }),
      el("p", { textContent: `The server derives attendance_date from its own trusted UTC clock converted to ${CFG.timezone}. Event timestamps (checked_in_at) are stored and returned in UTC ISO-8601 format.` }),
      el("p", { textContent: "Clients cannot supply or override attendance_date or checked_in_at during check-in." }),
    ]));

    // 6. Dynamic Endpoint Sections from OpenAPI
    for (const ep of state.endpoints) {
      const sec = el("section", { className: "doc-section", id: ep.id });

      const tryBtn = el("button", {
        type: "button",
        className: "btn-secondary try-inline-btn",
        textContent: "Open in Playground",
      });
      tryBtn.addEventListener("click", () => {
        selectEndpoint(ep.id);
        document.getElementById("right-panel").scrollIntoView({ behavior: "smooth" });
      });

      sec.appendChild(el("h2", { className: "section-h2", textContent: ep.summary }));
      if (ep.description) sec.appendChild(el("p", { textContent: ep.description.replace(/`/g, "") }));

      sec.appendChild(el("div", { className: "endpoint-banner" }, [
        el("span", { className: `method-badge method-${ep.method.toLowerCase()}`, textContent: ep.method }),
        el("code", { className: "endpoint-banner-path", textContent: ep.path }),
        makeCopyButton(`${CFG.baseUrl}${ep.path}`, false),
        tryBtn,
      ]));

      if (ep.path.includes("/attendance/")) {
        sec.appendChild(el("p", {
          className: "endpoint-desc",
          textContent: CFG.authRequired
            ? "Authentication: Requires X-API-Key header."
            : "Authentication: Optional (enforced via X-API-Key when ATTENDANCE_API_KEY is configured).",
        }));
      }

      // Parameters (only if present)
      if (ep.parameters.length) {
        sec.appendChild(el("h3", { className: "section-h3", textContent: "Parameters" }));
        const tbody = el("tbody");
        for (const p of ep.parameters) {
          const pSchema = resolveRef(p.schema);
          tbody.appendChild(el("tr", {}, [
            el("td", {}, [el("code", { className: "inline-code", textContent: p.name })]),
            el("td", { textContent: p.in }),
            el("td", {}, [el("code", { className: "inline-code", textContent: formatSchemaType(pSchema) })]),
            el("td", {}, [el("span", { className: p.required ? "req-tag" : "opt-tag", textContent: p.required ? "required" : "optional" })]),
            el("td", { textContent: formatConstraints(pSchema) || p.description || "—" }),
          ]));
        }
        sec.appendChild(el("div", { className: "table-wrap" }, [
          el("table", { className: "doc-table" }, [
            el("thead", {}, [el("tr", {}, [
              el("th", { textContent: "Name" }),
              el("th", { textContent: "In" }),
              el("th", { textContent: "Type" }),
              el("th", { textContent: "Required" }),
              el("th", { textContent: "Constraints" }),
            ])]),
            tbody,
          ]),
        ]));
      }

      // Request Body (only if present)
      const bodySchema = ep.requestBody?.content?.["application/json"]?.schema;
      if (bodySchema) {
        sec.appendChild(el("h3", { className: "section-h3", textContent: "Request body (application/json)" }));
        sec.appendChild(renderSchemaProperties(bodySchema, 0));
      }

      // Responses
      const respEntries = Object.entries(ep.responses);
      if (respEntries.length) {
        sec.appendChild(el("h3", { className: "section-h3", textContent: "Responses" }));
        const tbody = el("tbody");
        for (const [code, rDef] of respEntries) {
          const kind = code.startsWith("2") ? "2xx" : (code.startsWith("4") ? "4xx" : "5xx");
          const rSchema = rDef.content?.["application/json"]?.schema;
          tbody.appendChild(el("tr", {}, [
            el("td", {}, [el("span", { className: `status-chip status-${kind}`, textContent: code })]),
            el("td", { textContent: rDef.description || "—" }),
            el("td", {}, [rSchema ? el("code", { className: "inline-code", textContent: formatSchemaType(rSchema) }) : el("span", { textContent: "—" })]),
          ]));
        }
        sec.appendChild(el("div", { className: "table-wrap" }, [
          el("table", { className: "doc-table" }, [
            el("thead", {}, [el("tr", {}, [
              el("th", { textContent: "Status" }),
              el("th", { textContent: "Description" }),
              el("th", { textContent: "Schema" }),
            ])]),
            tbody,
          ]),
        ]));
      }

      root.appendChild(sec);
    }

    // 7. HTTP Status Codes
    const statusTbody = el("tbody");
    for (const st of STATUS_DOCS) {
      statusTbody.appendChild(el("tr", {}, [
        el("td", {}, [el("span", { className: `status-chip status-${st.kind}`, textContent: st.code })]),
        el("td", { textContent: st.title }),
        el("td", { textContent: st.when }),
        el("td", { textContent: st.action }),
      ]));
    }
    root.appendChild(el("section", { className: "doc-section", id: "status-codes" }, [
      el("h2", { className: "section-h2", textContent: "HTTP status codes" }),
      el("p", { textContent: "Only status codes actually implemented by the Attendance API are listed below." }),
      el("div", { className: "table-wrap" }, [
        el("table", { className: "doc-table" }, [
          el("thead", {}, [el("tr", {}, [
            el("th", { textContent: "Code" }),
            el("th", { textContent: "Meaning" }),
            el("th", { textContent: "When it occurs" }),
            el("th", { textContent: "Recommended client handling" }),
          ])]),
          statusTbody,
        ]),
      ]),
    ]));

    // 8. Error Handling
    root.appendChild(el("section", { className: "doc-section", id: "error-handling" }, [
      el("h2", { className: "section-h2", textContent: "Error handling" }),
      el("p", { textContent: "All errors return a structured ErrorResponse JSON envelope without exposing internal SQL details, stack traces, or raw invalid input values." }),
      makeCodeBlock("Illustrative 422 Validation Error", JSON.stringify({
        error: {
          code: "VALIDATION_ERROR",
          message: "Request validation failed.",
          details: [{ field: "body.employee_id", type: "string_pattern_mismatch" }],
        },
      }, null, 2)),
      makeCodeBlock("Illustrative 409 Duplicate Check-In Error", JSON.stringify({
        error: {
          code: "DUPLICATE_CHECK_IN",
          message: "Employee has already checked in for this attendance date.",
        },
      }, null, 2)),
    ]));

    // 9. Data Schemas
    const schemaSec = el("section", { className: "doc-section", id: "data-schemas" }, [
      el("h2", { className: "section-h2", textContent: "Data schemas" }),
      el("p", { textContent: "Rendered directly from components.schemas in /openapi.json." }),
    ]);
    for (const [name, sDef] of Object.entries(state.schemas)) {
      const block = el("div", { className: "schema-block", id: `schema-${name}` }, [
        el("div", { className: "schema-header" }, [
          el("span", { textContent: name }),
          el("span", { className: "opt-tag", textContent: sDef.type || "object" }),
        ]),
        el("div", { style: "padding: 12px 16px 0;" }, [renderSchemaProperties(sDef, 0)]),
      ]);
      schemaSec.appendChild(block);
    }
    root.appendChild(schemaSec);

    buildSearchIndex();
    setupScrollSync();
  }

  // Code Example Generators
  function buildCodeExample(ep, lang) {
    let urlPath = ep.path;
    const pathParams = ep.parameters.filter((p) => p.in === "path");
    for (const p of pathParams) {
      urlPath = urlPath.replace(`{${p.name}}`, p.name === "employee_id" ? "EMP-001" : "value");
    }
    const queryParams = ep.parameters.filter((p) => p.in === "query");
    const qs = queryParams.map((p) => `${encodeURIComponent(p.name)}=${encodeURIComponent(new Date().toISOString().slice(0, 10))}`).join("&");
    const fullUrl = `${CFG.baseUrl}${urlPath}${qs ? "?" + qs : ""}`;
    const bodySchema = ep.requestBody?.content?.["application/json"]?.schema;
    const sampleBody = bodySchema ? JSON.stringify(sampleForSchema(bodySchema), null, 2) : null;

    if (lang === "curl") {
      let cmd = `curl -s -X ${ep.method} "${fullUrl}"`;
      if (CFG.authRequired) cmd += ` \\\n  -H "X-API-Key: <your-api-key>"`;
      if (sampleBody) cmd += ` \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify(JSON.parse(sampleBody))}'`;
      return cmd;
    }
    if (lang === "js") {
      const headers = {};
      if (CFG.authRequired) headers["X-API-Key"] = "<your-api-key>";
      if (sampleBody) headers["Content-Type"] = "application/json";
      const opts = { method: ep.method };
      if (Object.keys(headers).length) opts.headers = headers;
      if (sampleBody) opts.body = "BODY_PLACEHOLDER";
      let optsStr = JSON.stringify(opts, null, 2);
      if (sampleBody) optsStr = optsStr.replace('"BODY_PLACEHOLDER"', `JSON.stringify(${sampleBody})`);
      return `const response = await fetch("${fullUrl}", ${optsStr});\nconst data = await response.json();\nconsole.log(response.status, data);`;
    }
    if (lang === "python") {
      let py = `import requests\n\n`;
      if (CFG.authRequired) py += `headers = {"X-API-Key": "<your-api-key>"}\n`;
      if (sampleBody) {
        py += `payload = ${sampleBody}\n`;
        py += `res = requests.${ep.method.toLowerCase()}("${fullUrl}", json=payload${CFG.authRequired ? ", headers=headers" : ""}, timeout=10)\n`;
      } else {
        py += `res = requests.${ep.method.toLowerCase()}("${fullUrl}"${CFG.authRequired ? ", headers=headers" : ""}, timeout=10)\n`;
      }
      py += `print(res.status_code, res.json())`;
      return py;
    }
    return "";
  }

  // Right Panel: Code Examples + Interactive API Playground
  function selectEndpoint(endpointId) {
    const ep = state.endpoints.find((e) => e.id === endpointId) || state.endpoints[0];
    if (!ep) return;
    state.activeEndpointId = ep.id;
    renderRightPanel(ep);
    highlightNav(ep.id);
  }

  function renderRightPanel(ep) {
    const root = document.getElementById("right-panel-root");
    clear(root);

    // Language Example Card
    const langTabs = [
      { id: "curl", label: "cURL" },
      { id: "js", label: "JavaScript Fetch" },
      { id: "python", label: "Python Requests" },
    ];
    const tabButtons = el("div", { className: "tabs", role: "tablist" });
    const codePre = el("pre", {}, [el("code", { textContent: buildCodeExample(ep, state.activeLang) })]);

    for (const t of langTabs) {
      const btn = el("button", {
        type: "button",
        role: "tab",
        className: "tab-btn",
        "aria-selected": String(state.activeLang === t.id),
        textContent: t.label,
      });
      btn.addEventListener("click", () => {
        state.activeLang = t.id;
        for (const child of tabButtons.children) child.setAttribute("aria-selected", "false");
        btn.setAttribute("aria-selected", "true");
        codePre.firstChild.textContent = buildCodeExample(ep, t.id);
      });
      tabButtons.appendChild(btn);
    }

    const exampleCard = el("div", { className: "panel-card" }, [
      el("div", { className: "tab-bar" }, [
        tabButtons,
        makeCopyButton(() => buildCodeExample(ep, state.activeLang), false),
      ]),
      el("div", { className: "code-block", style: "margin:0;border:0;border-radius:0;" }, [codePre]),
    ]);
    root.appendChild(exampleCard);

    // Interactive API Playground Card
    const pgCard = el("div", { className: "panel-card", id: "api-playground" });
    const epSelect = el("select", { className: "pg-select", "aria-label": "Select API endpoint" });
    for (const item of state.endpoints) {
      epSelect.appendChild(el("option", { value: item.id, textContent: `${item.method} ${item.path}`, ...(item.id === ep.id ? { selected: "selected" } : {}) }));
    }
    epSelect.addEventListener("change", () => selectEndpoint(epSelect.value));

    pgCard.appendChild(el("div", { className: "tab-bar" }, [
      el("strong", { style: "font-size:13px;", textContent: "Interactive API Playground" }),
      el("span", { className: `method-badge method-${ep.method.toLowerCase()}`, textContent: ep.method }),
    ]));

    const pgBody = el("div", { className: "playground-body" });
    pgBody.appendChild(el("div", { className: "pg-field" }, [
      el("label", { className: "pg-label", textContent: "Endpoint" }),
      epSelect,
    ]));

    if (ep.method === "POST") {
      pgBody.appendChild(el("div", { className: "callout warn", style: "margin:8px 0 12px;padding:10px 12px;font-size:12.5px;" }, [
        el("span", { textContent: "Executing POST check-in creates a real database record for today. Use a synthetic ID (e.g. TEST-001)." }),
      ]));
    }

    const paramInputs = {};
    for (const p of ep.parameters) {
      const defVal = p.name === "employee_id" ? "EMP-001" : (p.name === "date" ? new Date().toISOString().slice(0, 10) : "");
      const input = el("input", {
        type: "text",
        className: "pg-input",
        value: defVal,
        placeholder: p.name === "date" ? "YYYY-MM-DD" : p.name,
        "aria-label": p.name,
      });
      paramInputs[p.name] = { input, spec: p };
      pgBody.appendChild(el("div", { className: "pg-field" }, [
        el("label", { className: "pg-label" }, [
          el("span", { textContent: `${p.name} (${p.in})` }),
          el("span", { className: p.required ? "req-tag" : "opt-tag", textContent: p.required ? "required" : "optional" }),
        ]),
        input,
      ]));
    }

    const apiKeyInput = el("input", {
      type: "password",
      className: "pg-input",
      placeholder: CFG.authRequired ? "Required X-API-Key" : "Optional X-API-Key",
      autocomplete: "off",
    });
    if (ep.path.includes("/attendance/")) {
      pgBody.appendChild(el("div", { className: "pg-field" }, [
        el("label", { className: "pg-label" }, [
          el("span", { textContent: "X-API-Key header" }),
          el("span", { className: CFG.authRequired ? "req-tag" : "opt-tag", textContent: CFG.authRequired ? "required" : "optional" }),
        ]),
        apiKeyInput,
      ]));
    }

    let bodyTextarea = null;
    const bodySchema = ep.requestBody?.content?.["application/json"]?.schema;
    const defaultBodyText = bodySchema ? JSON.stringify(sampleForSchema(bodySchema), null, 2) : "";
    const jsonErrEl = el("div", { className: "pg-error-inline", hidden: "true" });

    if (bodySchema) {
      bodyTextarea = el("textarea", { className: "pg-textarea", spellcheck: "false", "aria-label": "JSON request body" });
      bodyTextarea.value = defaultBodyText;
      bodyTextarea.addEventListener("input", () => {
        try {
          JSON.parse(bodyTextarea.value);
          jsonErrEl.hidden = true;
          jsonErrEl.textContent = "";
        } catch (err) {
          jsonErrEl.hidden = false;
          jsonErrEl.textContent = `Invalid JSON: ${err.message}`;
        }
      });
      pgBody.appendChild(el("div", { className: "pg-field" }, [
        el("label", { className: "pg-label" }, [
          el("span", { textContent: "Request Body (JSON)" }),
          el("span", { className: "req-tag", textContent: "required" }),
        ]),
        bodyTextarea,
        jsonErrEl,
      ]));
    }

    const validationErr = el("div", { className: "pg-error-inline", hidden: "true" });
    const sendBtn = el("button", { type: "button", className: "btn-primary", textContent: "Send Request" });
    const cancelBtn = el("button", { type: "button", className: "btn-secondary", textContent: "Cancel", hidden: "true" });
    const resetBtn = el("button", { type: "button", className: "btn-secondary", textContent: "Reset" });

    pgBody.appendChild(validationErr);
    pgBody.appendChild(el("div", { className: "pg-actions" }, [sendBtn, cancelBtn, resetBtn]));

    const respContainer = el("div", { hidden: "true" });
    pgCard.appendChild(pgBody);
    pgCard.appendChild(respContainer);
    root.appendChild(pgCard);

    resetBtn.addEventListener("click", () => {
      for (const [name, obj] of Object.entries(paramInputs)) {
        obj.input.value = name === "employee_id" ? "EMP-001" : (name === "date" ? new Date().toISOString().slice(0, 10) : "");
      }
      if (bodyTextarea) bodyTextarea.value = defaultBodyText;
      apiKeyInput.value = "";
      jsonErrEl.hidden = true;
      validationErr.hidden = true;
      respContainer.hidden = true;
    });

    cancelBtn.addEventListener("click", () => {
      if (state.inflightController) state.inflightController.abort();
    });

    sendBtn.addEventListener("click", async () => {
      validationErr.hidden = true;
      for (const [name, obj] of Object.entries(paramInputs)) {
        if (obj.spec.required && !obj.input.value.trim()) {
          validationErr.textContent = `Parameter "${name}" is required.`;
          validationErr.hidden = false;
          return;
        }
      }
      if (bodyTextarea) {
        try {
          JSON.parse(bodyTextarea.value);
        } catch (err) {
          validationErr.textContent = `Fix JSON syntax before sending: ${err.message}`;
          validationErr.hidden = false;
          return;
        }
      }

      let targetPath = ep.path;
      const queryParts = [];
      for (const [name, obj] of Object.entries(paramInputs)) {
        const val = obj.input.value.trim();
        if (obj.spec.in === "path") targetPath = targetPath.replace(`{${name}}`, encodeURIComponent(val));
        else if (obj.spec.in === "query" && val) queryParts.push(`${encodeURIComponent(name)}=${encodeURIComponent(val)}`);
      }
      const url = `${CFG.baseUrl}${targetPath}${queryParts.length ? "?" + queryParts.join("&") : ""}`;

      const headers = {};
      if (apiKeyInput.value.trim()) headers["X-API-Key"] = apiKeyInput.value.trim();
      if (bodyTextarea) headers["Content-Type"] = "application/json";

      state.inflightController = new AbortController();
      sendBtn.disabled = true;
      sendBtn.textContent = "Sending...";
      cancelBtn.hidden = false;

      const t0 = performance.now();
      try {
        const res = await fetch(url, {
          method: ep.method,
          headers,
          body: bodyTextarea ? bodyTextarea.value : undefined,
          signal: state.inflightController.signal,
        });
        const elapsed = Math.round(performance.now() - t0);
        const text = await res.text();
        const bytes = new TextEncoder().encode(text).length;
        renderPlaygroundResponse(respContainer, res.status, elapsed, bytes, text);
      } catch (err) {
        const elapsed = Math.round(performance.now() - t0);
        const msg = err.name === "AbortError" ? "Request cancelled by user." : `Network error: ${err.message}`;
        renderPlaygroundResponse(respContainer, 0, elapsed, 0, msg);
      } finally {
        state.inflightController = null;
        sendBtn.disabled = false;
        sendBtn.textContent = "Send Request";
        cancelBtn.hidden = true;
      }
    });
  }

  function renderPlaygroundResponse(container, status, durationMs, bytes, rawText) {
    clear(container);
    container.hidden = false;

    let parsed = null;
    try { parsed = JSON.parse(rawText); } catch {}
    state.lastResponseText = rawText;
    state.lastResponseJson = parsed;
    state.rawMode = false;

    const kind = status >= 200 && status < 300 ? "2xx" : (status >= 400 && status < 500 ? "4xx" : "5xx");
    const statusLabel = status === 0 ? "ERR" : String(status);

    const toggleRawBtn = el("button", { type: "button", className: "copy-btn", textContent: "Raw" });
    const pre = el("pre", {}, [el("code", { textContent: parsed ? JSON.stringify(parsed, null, 2) : (rawText || "(Empty response)") })]);

    toggleRawBtn.addEventListener("click", () => {
      state.rawMode = !state.rawMode;
      toggleRawBtn.textContent = state.rawMode ? "Formatted" : "Raw";
      pre.firstChild.textContent = state.rawMode
        ? (rawText || "(Empty response)")
        : (parsed ? JSON.stringify(parsed, null, 2) : (rawText || "(Empty response)"));
    });

    container.appendChild(el("div", { className: "pg-response-meta" }, [
      el("div", { style: "display:flex;align-items:center;gap:8px;" }, [
        el("span", { className: `status-chip status-${kind}`, textContent: statusLabel }),
        el("span", { textContent: `${durationMs} ms · ${bytes} B` }),
      ]),
      el("div", { style: "display:flex;gap:6px;" }, [
        toggleRawBtn,
        makeCopyButton(() => pre.firstChild.textContent, false),
      ]),
    ]));
    container.appendChild(el("div", { className: "code-block", style: "margin:0;border:0;border-radius:0;" }, [pre]));
  }

  // Service Health Polling (no-op if health pill is not present)
  async function checkHealth() {
    const pill = document.getElementById("health-pill");
    const txt = document.getElementById("health-text");
    if (!pill || !txt) return;
    pill.setAttribute("data-state", "checking");
    txt.textContent = "Checking";

    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 5000);
    try {
      const res = await fetch(`${CFG.baseUrl}/api/v1/health`, { signal: ctrl.signal, cache: "no-store" });
      if (res.ok) {
        const body = await res.json();
        if (body && body.status === "ok") {
          state.lastHealthOkAt = new Date().toLocaleTimeString();
          pill.setAttribute("data-state", "operational");
          txt.textContent = "Operational";
          pill.title = `Operational · Last checked ${state.lastHealthOkAt}`;
          return;
        }
        pill.setAttribute("data-state", "degraded");
        txt.textContent = "Degraded";
        return;
      }
      pill.setAttribute("data-state", res.status >= 500 ? "unavailable" : "degraded");
      txt.textContent = res.status >= 500 ? "Unavailable" : "Degraded";
    } catch {
      pill.setAttribute("data-state", "unavailable");
      txt.textContent = "Unavailable";
    } finally {
      clearTimeout(timer);
    }
  }

  function startHealthPolling() {
    if (!document.getElementById("health-pill")) return;
    checkHealth();
    if (state.healthTimer) clearInterval(state.healthTimer);
    state.healthTimer = setInterval(() => {
      if (!document.hidden) checkHealth();
    }, 30000);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) checkHealth();
    });
  }

  // Search Modal
  function buildSearchIndex() {
    const items = [
      { id: "overview", title: "Overview", kind: "Guide", text: "Attendance API BE-018 REST overview" },
      { id: "quick-start", title: "Quick start", kind: "Guide", text: "EMP-001 curl check-in retrieve record" },
      { id: "base-url", title: "Base URL", kind: "Guide", text: "/api/v1 origin X-API-Key" },
      { id: "attendance-rules", title: "Attendance rules", kind: "Guide", text: "duplicate 409 unique employee_id validation" },
      { id: "timezone-handling", title: "Date and timezone handling", kind: "Guide", text: `${CFG.timezone} UTC ISO-8601` },
      { id: "status-codes", title: "HTTP status codes", kind: "Reference", text: STATUS_DOCS.map((s) => `${s.code} ${s.title}`).join(" ") },
      { id: "error-handling", title: "Error handling", kind: "Reference", text: "VALIDATION_ERROR DUPLICATE_CHECK_IN ATTENDANCE_NOT_FOUND DATABASE_BUSY" },
      { id: "data-schemas", title: "Data schemas", kind: "Reference", text: Object.keys(state.schemas).join(" ") },
    ];
    for (const ep of state.endpoints) {
      const paramNames = ep.parameters.map((p) => p.name).join(" ");
      items.push({
        id: ep.id,
        title: `${ep.method} ${ep.path}`,
        kind: ep.summary,
        endpointId: ep.id,
        text: `${ep.method} ${ep.path} ${ep.summary} ${ep.description} ${paramNames}`,
      });
    }
    for (const sName of Object.keys(state.schemas)) {
      items.push({
        id: `schema-${sName}`,
        title: sName,
        kind: "Schema",
        text: `${sName} ${Object.keys(state.schemas[sName].properties || {}).join(" ")}`,
      });
    }
    state.searchIndex = items;
  }

  function highlightTextNode(text, query) {
    const span = el("span");
    if (!query) {
      span.textContent = text;
      return span;
    }
    const lower = text.toLowerCase();
    const q = query.toLowerCase();
    let idx = 0;
    while (idx < text.length) {
      const found = lower.indexOf(q, idx);
      if (found === -1) {
        span.appendChild(document.createTextNode(text.slice(idx)));
        break;
      }
      if (found > idx) span.appendChild(document.createTextNode(text.slice(idx, found)));
      span.appendChild(el("mark", { textContent: text.slice(found, found + q.length) }));
      idx = found + q.length;
    }
    return span;
  }

  function renderSearchResults(query) {
    const box = document.getElementById("search-results");
    clear(box);
    const q = query.trim().toLowerCase();
    const matches = state.searchIndex.filter((it) => !q || it.title.toLowerCase().includes(q) || it.kind.toLowerCase().includes(q) || it.text.toLowerCase().includes(q));

    if (!matches.length) {
      box.appendChild(el("div", { className: "search-empty", textContent: `No documentation matches "${query}". Try "check-in", "409", or "AttendanceRecord".` }));
      return;
    }

    state.searchSelectedIdx = Math.min(state.searchSelectedIdx, matches.length - 1);
    matches.forEach((m, i) => {
      const btn = el("button", {
        type: "button",
        className: i === state.searchSelectedIdx ? "search-item selected" : "search-item",
        role: "option",
        "data-target-id": m.id,
      }, [
        highlightTextNode(m.title, q),
        el("span", { className: "opt-tag", textContent: m.kind }),
      ]);
      btn.addEventListener("click", () => {
        navigateToHash(m.id, m.endpointId);
        closeSearchModal();
      });
      box.appendChild(btn);
    });
  }

  function openSearchModal() {
    const backdrop = document.getElementById("search-modal-backdrop");
    const input = document.getElementById("search-modal-input");
    backdrop.hidden = false;
    state.searchSelectedIdx = 0;
    renderSearchResults(input.value);
    input.focus();
  }

  function closeSearchModal() {
    document.getElementById("search-modal-backdrop").hidden = true;
  }

  // Navigation, Scroll Sync & Drawers
  function navigateToHash(id, endpointId) {
    if (window.location.hash !== `#${id}`) {
      history.pushState(null, "", `#${id}`);
    }
    const target = document.getElementById(id);
    if (target) target.scrollIntoView({ behavior: "smooth" });
    if (endpointId) selectEndpoint(endpointId);
    highlightNav(id);
  }

  function highlightNav(id) {
    for (const a of document.querySelectorAll(".nav-link")) {
      const active = a.getAttribute("data-nav-id") === id;
      a.classList.toggle("active", active);
      if (active) {
        document.getElementById("breadcrumb-current").textContent = a.querySelector(".nav-link-text")?.textContent || id;
      }
    }
  }

  function setupScrollSync() {
    const sections = document.querySelectorAll(".doc-section");
    if (!("IntersectionObserver" in window)) return;
    const obs = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) highlightNav(entry.target.id);
      }
    }, { rootMargin: "-80px 0px -65% 0px" });
    sections.forEach((s) => obs.observe(s));
  }

  function openMobileDrawer() {
    document.getElementById("sidebar-nav").classList.add("open");
    document.getElementById("drawer-backdrop").classList.add("open");
    document.getElementById("mobile-menu-btn").setAttribute("aria-expanded", "true");
    document.body.classList.add("drawer-open");
  }

  function closeMobileDrawer() {
    document.getElementById("sidebar-nav").classList.remove("open");
    document.getElementById("drawer-backdrop").classList.remove("open");
    document.getElementById("mobile-menu-btn").setAttribute("aria-expanded", "false");
    document.body.classList.remove("drawer-open");
  }

  // Theme Switcher (Light -> Dark -> System)
  function initTheme() {
    const modes = ["light", "dark", "system"];
    let current = "system";
    try { current = localStorage.getItem("be018_theme") || "system"; } catch {}

    function apply(mode) {
      current = mode;
      try { localStorage.setItem("be018_theme", mode); } catch {}
      const dark = mode === "dark" || (mode === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
      if (dark) document.documentElement.setAttribute("data-theme", "dark");
      else document.documentElement.removeAttribute("data-theme");
      const label = mode.charAt(0).toUpperCase() + mode.slice(1);
      document.getElementById("theme-label").textContent = label;
      document.getElementById("theme-toggle-btn").title = `Theme: ${label}`;
    }

    apply(current);
    document.getElementById("theme-toggle-btn").addEventListener("click", () => {
      const next = modes[(modes.indexOf(current) + 1) % modes.length];
      apply(next);
    });
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
      if (current === "system") apply("system");
    });
  }

  // Load OpenAPI Spec with error recovery
  async function loadOpenApiSpec() {
    const root = document.getElementById("doc-root");
    try {
      const res = await fetch(`${CFG.baseUrl}/openapi.json`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      state.spec = await res.json();
      state.endpoints = extractEndpoints(state.spec);
      state.schemas = state.spec.components?.schemas || {};

      renderSidebar("");
      renderDocumentation();

      const hashId = window.location.hash.replace(/^#/, "");
      const matchedEp = state.endpoints.find((e) => e.id === hashId);
      selectEndpoint(matchedEp ? matchedEp.id : state.endpoints[0]?.id);
      if (hashId) {
        const elTarget = document.getElementById(hashId);
        if (elTarget) elTarget.scrollIntoView();
        highlightNav(hashId);
      }
    } catch (err) {
      clear(root);
      const retry = el("button", { type: "button", className: "btn-primary", textContent: "Retry loading OpenAPI" });
      retry.addEventListener("click", loadOpenApiSpec);
      root.appendChild(el("div", { className: "callout warn" }, [
        el("div", {}, [
          el("strong", { textContent: "Failed to load OpenAPI specification" }),
          el("p", { textContent: `Could not fetch /openapi.json (${err.message}).` }),
          retry,
        ]),
      ]));
    }
  }

  function bindGlobalEvents() {
    if (navigator.platform && navigator.platform.toUpperCase().includes("MAC")) {
      document.getElementById("search-kbd").textContent = "Cmd+K";
    }
    if (!CFG.githubUrl) document.getElementById("github-link").hidden = true;

    document.getElementById("sidebar-filter").addEventListener("input", (e) => renderSidebar(e.target.value));
    document.getElementById("mobile-menu-btn").addEventListener("click", openMobileDrawer);
    document.getElementById("mobile-close-btn").addEventListener("click", closeMobileDrawer);
    document.getElementById("drawer-backdrop").addEventListener("click", closeMobileDrawer);
    const healthPill = document.getElementById("health-pill");
    if (healthPill) healthPill.addEventListener("click", checkHealth);

    // More dropdown
    const moreBtn = document.getElementById("more-menu-btn");
    const moreMenu = document.getElementById("more-menu");
    moreBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const open = moreMenu.hidden;
      moreMenu.hidden = !open;
      moreBtn.setAttribute("aria-expanded", String(open));
    });
    document.addEventListener("click", () => {
      moreMenu.hidden = true;
      moreBtn.setAttribute("aria-expanded", "false");
    });

    // Search Modal
    document.getElementById("open-search-btn").addEventListener("click", openSearchModal);
    document.getElementById("search-close-btn").addEventListener("click", closeSearchModal);
    document.getElementById("search-modal-backdrop").addEventListener("click", (e) => {
      if (e.target.id === "search-modal-backdrop") closeSearchModal();
    });
    const searchInput = document.getElementById("search-modal-input");
    searchInput.addEventListener("input", (e) => {
      state.searchSelectedIdx = 0;
      renderSearchResults(e.target.value);
    });

    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        openSearchModal();
        return;
      }
      if (e.key === "Escape") {
        closeSearchModal();
        closeMobileDrawer();
        moreMenu.hidden = true;
        return;
      }
      const modalOpen = !document.getElementById("search-modal-backdrop").hidden;
      if (modalOpen) {
        const items = document.querySelectorAll("#search-results .search-item");
        if (!items.length) return;
        if (e.key === "ArrowDown") {
          e.preventDefault();
          state.searchSelectedIdx = (state.searchSelectedIdx + 1) % items.length;
          renderSearchResults(searchInput.value);
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          state.searchSelectedIdx = (state.searchSelectedIdx - 1 + items.length) % items.length;
          renderSearchResults(searchInput.value);
        } else if (e.key === "Enter") {
          e.preventDefault();
          items[state.searchSelectedIdx]?.click();
        }
      }
    });

    window.addEventListener("hashchange", () => {
      const id = window.location.hash.replace(/^#/, "") || "overview";
      const ep = state.endpoints.find((x) => x.id === id);
      if (ep) selectEndpoint(ep.id);
      highlightNav(id);
    });
  }

  initTheme();
  bindGlobalEvents();
  startHealthPolling();
  loadOpenApiSpec();
})();
