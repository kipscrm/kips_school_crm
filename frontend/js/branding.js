function renderBrandingData(data) {
    if (!data) return;
    const name = data.school_name || "EduFlow CRM";
    const address = data.address || "";
    const tagline = data.tagline || "";
    const logoUrl = data.logo_url || "";

    document.querySelectorAll("[data-school-name]").forEach(el => {
        el.textContent = name;
    });

    document.querySelectorAll("[data-school-address]").forEach(el => {
        el.textContent = address;
        el.classList.toggle("hidden", !address);
    });

    document.querySelectorAll("[data-school-tagline]").forEach(el => {
        el.textContent = tagline;
        el.classList.toggle("hidden", !tagline);
    });

    document.querySelectorAll("[data-school-footer]").forEach(el => {
        el.textContent = `© 2026 ${name}. All rights reserved.`;
    });

    if (logoUrl) {
        document.querySelectorAll("[data-school-logo-img]").forEach(img => {
            img.src = logoUrl;
            img.classList.remove("hidden");
        });
        document.querySelectorAll("[data-school-logo-icon]").forEach(icon => {
            icon.classList.add("hidden");
        });
    }

    if (document.title.includes("—")) {
        const suffix = document.title.split("—")[1].trim();
        document.title = `${name} — ${suffix}`;
    } else {
        document.title = name;
    }
}

async function applySchoolBranding() {
    try {
        const cached = localStorage.getItem("school_branding_cache");
        if (cached) renderBrandingData(JSON.parse(cached));
    } catch (_) {}

    try {
        const res = await fetch("/api/academic/school-profile");
        if (!res.ok) return;
        const data = await res.json();
        localStorage.setItem("school_branding_cache", JSON.stringify(data));
        renderBrandingData(data);
    } catch (_) {}
}

document.addEventListener("DOMContentLoaded", applySchoolBranding);