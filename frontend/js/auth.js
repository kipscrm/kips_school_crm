function redirectByRole(role) {
    const cleanRole = (role || "").trim().toLowerCase();
    if (cleanRole === "admin") {
        window.location.href = "admin-dashboard.html";
    } else if (cleanRole === "staff") {
        window.location.href = "staff-dashboard.html";
    } else if (cleanRole === "user") {
        window.location.href = "user-dashboard.html";
    } else {
        alert(`Unauthorized role: ${role}`);
    }
}

function checkAuth(allowedRoles = []) {
    const token = localStorage.getItem("crm_token");
    const role = (localStorage.getItem("crm_role") || "").trim().toLowerCase();

    if (!token || !role) {
        window.location.href = "index.html";
        return null;
    }

    if (allowedRoles.length > 0 && !allowedRoles.includes(role)) {
        redirectByRole(role);
        return null;
    }

    return {
        token,
        role,
        name: localStorage.getItem("crm_name") || "User"
    };
}

function logout() {
    localStorage.removeItem("crm_token");
    localStorage.removeItem("crm_role");
    localStorage.removeItem("crm_name");
    window.location.href = "index.html";
}