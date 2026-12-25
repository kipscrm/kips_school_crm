const API_BASE = "/api";
const API_BASE_URL = API_BASE;
window.API_BASE = API_BASE;
window.API_BASE_URL = API_BASE_URL;

function escapeHtml(value) {
    return String(value ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function getCookie(name) {
    if (!document.cookie) return null;
    const match = document.cookie
        .split(";")
        .map(part => part.trim())
        .find(part => part.startsWith(`${name}=`));
    if (!match) return null;
    return decodeURIComponent(match.slice(name.length + 1));
}

window.escapeHtml = escapeHtml;
window.getCookie = getCookie;

async function apiRequest(endpoint, method = "GET", body = null) {
    const normalizedMethod = String(method || "GET").toUpperCase();
    const token = localStorage.getItem("crm_token");
    const headers = { "Content-Type": "application/json" };

    if (token) {
        headers["Authorization"] = `Bearer ${token}`;
    }

    if (["POST", "PUT", "PATCH", "DELETE"].includes(normalizedMethod)) {
        const csrfToken = getCookie("csrf_access_token");
        if (csrfToken) {
            headers["X-CSRF-TOKEN"] = csrfToken;
        }
    }

    const config = {
        method: normalizedMethod,
        headers,
        credentials: "same-origin"
    };

    if (body !== null && body !== undefined) {
        config.body = typeof body === "string" ? body : JSON.stringify(body);
    }

    const response = await fetch(`${API_BASE_URL}${endpoint}`, config);
    const rawText = await response.text();

    let data = {};
    try {
        data = rawText ? JSON.parse(rawText) : {};
    } catch (_) {
        throw new Error(`Server error (HTTP ${response.status}). Check Flask terminal.`);
    }

    if ((response.status === 401 || response.status === 422) && endpoint !== "/auth/login") {
        const msg = (data.msg || data.error || "").toLowerCase();
        if (
            msg.includes("expired") ||
            msg.includes("signature") ||
            msg.includes("missing authorization") ||
            msg.includes("subject") ||
            msg.includes("token")
        ) {
            localStorage.removeItem("crm_token");
            localStorage.removeItem("crm_role");
            localStorage.removeItem("crm_name");
            localStorage.removeItem("school_branding_cache");
            window.location.href = "index.html";
            throw new Error("Session expired. Please sign in again.");
        }
    }

    if (!response.ok) {
        throw new Error(data.error || data.msg || `Request failed (${response.status})`);
    }

    return data;
}

window.apiRequest = apiRequest;
