document.addEventListener("DOMContentLoaded", function () {
    const sidebar = document.getElementById("cms-sidebar");
    const sidebarToggle = document.getElementById("cms-sidebar-toggle");
    const navButtons = document.querySelectorAll("[data-tab-target]");
    const tabs = document.querySelectorAll(".cms-tab");

    function activateTab(tabId) {
        if (!tabId) return;
        const targetTab = document.getElementById(tabId);
        if (!targetTab) return;

        tabs.forEach(function (tab) {
            tab.classList.toggle("active", tab.id === tabId);
        });

        document.querySelectorAll(".cms-nav-btn").forEach(function (btn) {
            btn.classList.toggle("active", btn.dataset.tabTarget === tabId);
        });

        if (window.history && window.history.replaceState) {
            window.history.replaceState(null, "", "?tab=" + encodeURIComponent(tabId) + "#" + tabId);
        }

        if (sidebar && sidebar.classList.contains("open")) {
            sidebar.classList.remove("open");
            if (sidebarToggle) sidebarToggle.setAttribute("aria-expanded", "false");
        }
    }

    const params = new URLSearchParams(window.location.search);
    const initialTab =
        (window.location.hash && window.location.hash.slice(1)) ||
        params.get("tab") ||
        document.body.dataset.activeTab ||
        "overview";
    activateTab(initialTab);

    navButtons.forEach(function (btn) {
        btn.addEventListener("click", function () {
            activateTab(btn.dataset.tabTarget);
        });
    });

    if (sidebar && sidebarToggle) {
        sidebarToggle.addEventListener("click", function () {
            const isOpen = !sidebar.classList.contains("open");
            sidebar.classList.toggle("open", isOpen);
            sidebarToggle.setAttribute("aria-expanded", String(isOpen));
        });

        document.addEventListener("click", function (event) {
            if (
                sidebar.classList.contains("open") &&
                !sidebar.contains(event.target) &&
                !sidebarToggle.contains(event.target)
            ) {
                sidebar.classList.remove("open");
                sidebarToggle.setAttribute("aria-expanded", "false");
            }
        });
    }

    // Dismiss flash messages
    document.querySelectorAll(".cms-flash-close").forEach(function (btn) {
        btn.addEventListener("click", function () {
            const flash = btn.closest(".cms-flash");
            if (flash) flash.remove();
        });
    });

    // Confirmation dialogs for destructive actions
    document.querySelectorAll("form[data-confirm]").forEach(function (form) {
        form.addEventListener("submit", function (event) {
            if (!window.confirm(form.dataset.confirm)) {
                event.preventDefault();
            }
        });
    });

    // Loading state on form submission
    document.querySelectorAll("form.cms-form").forEach(function (form) {
        form.addEventListener("submit", function () {
            const submitBtn = form.querySelector('button[type="submit"]');
            if (submitBtn && !submitBtn.disabled) {
                submitBtn.dataset.originalText = submitBtn.textContent;
                submitBtn.textContent = "Saving...";
                submitBtn.disabled = true;
            }
        });
    });

    // Live image / PDF previews before upload
    document.querySelectorAll("[data-preview-target]").forEach(function (input) {
        input.addEventListener("change", function () {
            const previewEl = document.getElementById(input.dataset.previewTarget);
            if (!previewEl || !input.files || !input.files[0]) return;
            const file = input.files[0];
            const url = URL.createObjectURL(file);

            if (file.type === "application/pdf") {
                previewEl.innerHTML =
                    '<p class="cms-muted" style="margin-bottom:8px;">Selected PDF: ' +
                    file.name +
                    '</p><iframe class="cms-pdf-frame" src="' +
                    url +
                    '" title="Selected PDF Preview"></iframe>';
            } else if (file.type.startsWith("image/")) {
                previewEl.innerHTML =
                    '<img class="cms-preview-img" src="' + url + '" alt="Selected preview">';
            }
        });
    });

    // Generic Edit/Reset helper for CRUD sections
    function setupCrudEditor(config) {
        const form = document.getElementById(config.formId);
        if (!form) return;
        const heading = document.getElementById(config.headingId);
        const submitBtn = document.getElementById(config.submitId);
        const cancelBtn = document.getElementById(config.cancelId);

        document.querySelectorAll(config.editSelector).forEach(function (btn) {
            btn.addEventListener("click", function () {
                Object.keys(config.fields).forEach(function (fieldId) {
                    const el = document.getElementById(fieldId);
                    if (!el) return;
                    const dataKey = config.fields[fieldId];
                    const val = btn.dataset[dataKey] || "";
                    if (el.type === "checkbox") {
                        el.checked = val === "1";
                    } else {
                        el.value = val;
                    }
                });

                if (heading) heading.textContent = config.editHeading;
                if (submitBtn) submitBtn.textContent = config.editButtonText;
                if (cancelBtn) cancelBtn.hidden = false;
                form.scrollIntoView({ behavior: "smooth", block: "start" });
            });
        });

        if (cancelBtn) {
            cancelBtn.addEventListener("click", function () {
                form.reset();
                if (config.idField) {
                    const idEl = document.getElementById(config.idField);
                    if (idEl) idEl.value = "";
                }
                if (heading) heading.textContent = config.addHeading;
                if (submitBtn) submitBtn.textContent = config.addButtonText;
                cancelBtn.hidden = true;
            });
        }
    }

    setupCrudEditor({
        formId: "nav-form",
        headingId: "nav-form-heading",
        submitId: "nav-save-btn",
        cancelId: "nav-cancel-btn",
        editSelector: ".edit-nav",
        idField: "nav_id",
        addHeading: "Add Navigation Link",
        editHeading: "Edit Navigation Link",
        addButtonText: "Add Nav Link",
        editButtonText: "Update Nav Link",
        fields: {
            nav_id: "id",
            nav_label: "label",
            nav_href: "href",
            nav_visible: "visible"
        }
    });

    setupCrudEditor({
        formId: "highlight-form",
        headingId: "highlight-form-heading",
        submitId: "highlight-save-btn",
        cancelId: "highlight-cancel-btn",
        editSelector: ".edit-highlight",
        idField: "highlight_id",
        addHeading: "Add About Highlight / Achievement",
        editHeading: "Edit About Highlight",
        addButtonText: "Add Highlight",
        editButtonText: "Update Highlight",
        fields: {
            highlight_id: "id",
            highlight_badge: "badge",
            highlight_title: "title",
            highlight_description: "description",
            highlight_visible: "visible"
        }
    });

    setupCrudEditor({
        formId: "edu-form",
        headingId: "edu-form-heading",
        submitId: "edu-save-btn",
        cancelId: "edu-cancel-btn",
        editSelector: ".edit-education",
        idField: "education_id",
        addHeading: "Add Education Entry",
        editHeading: "Edit Education Entry",
        addButtonText: "Add Education",
        editButtonText: "Update Education",
        fields: {
            education_id: "id",
            edu_marker: "marker",
            edu_degree: "degree",
            edu_institution: "institution",
            edu_field: "field",
            edu_duration: "duration",
            edu_cgpa: "cgpa",
            edu_description: "description",
            edu_visible: "visible"
        }
    });

    setupCrudEditor({
        formId: "cat-form",
        headingId: "cat-form-heading",
        submitId: "cat-save-btn",
        cancelId: "cat-cancel-btn",
        editSelector: ".edit-category",
        idField: "category_id",
        addHeading: "Add Skill Category",
        editHeading: "Edit Skill Category",
        addButtonText: "Add Category",
        editButtonText: "Update Category",
        fields: {
            category_id: "id",
            cat_badge: "badge",
            cat_name: "name",
            cat_visible: "visible"
        }
    });

    setupCrudEditor({
        formId: "skill-form",
        headingId: "skill-form-heading",
        submitId: "skill-save-btn",
        cancelId: "skill-cancel-btn",
        editSelector: ".edit-skill",
        idField: "skill_id",
        addHeading: "Add Skill",
        editHeading: "Edit Skill",
        addButtonText: "Add Skill",
        editButtonText: "Update Skill",
        fields: {
            skill_id: "id",
            skill_category_id: "categoryId",
            skill_name: "name",
            skill_proficiency: "proficiency",
            skill_icon: "icon",
            skill_visible: "visible"
        }
    });

    setupCrudEditor({
        formId: "project-form",
        headingId: "form-heading",
        submitId: "save-button",
        cancelId: "cancel-edit",
        editSelector: ".edit-project",
        idField: "project_id",
        addHeading: "Add New Project",
        editHeading: "Edit Project",
        addButtonText: "Add Project",
        editButtonText: "Save Changes",
        fields: {
            project_id: "id",
            title: "title",
            description: "description",
            tech: "tech",
            github_url: "github",
            live_url: "live",
            image_url: "image",
            featured: "featured",
            project_visible: "visible"
        }
    });

    setupCrudEditor({
        formId: "exp-form",
        headingId: "exp-form-heading",
        submitId: "exp-save-btn",
        cancelId: "exp-cancel-btn",
        editSelector: ".edit-experience",
        idField: "experience_id",
        addHeading: "Add Experience",
        editHeading: "Edit Experience",
        addButtonText: "Add Experience",
        editButtonText: "Update Experience",
        fields: {
            experience_id: "id",
            exp_organization: "organization",
            exp_designation: "designation",
            exp_duration: "duration",
            exp_description: "description",
            exp_visible: "visible"
        }
    });

    setupCrudEditor({
        formId: "cert-form",
        headingId: "cert-form-heading",
        submitId: "cert-save-btn",
        cancelId: "cert-cancel-btn",
        editSelector: ".edit-certification",
        idField: "certification_id",
        addHeading: "Add Certification",
        editHeading: "Edit Certification",
        addButtonText: "Add Certification",
        editButtonText: "Update Certification",
        fields: {
            certification_id: "id",
            cert_title: "title",
            cert_issuer: "issuer",
            cert_date: "date",
            cert_url: "url",
            cert_visible: "visible"
        }
    });

    // Dynamic social link row builders (Contact & Footer)
    const addOtherLinkBtn = document.getElementById("add-other-link");
    const otherLinksList = document.getElementById("other-links-list");
    if (addOtherLinkBtn && otherLinksList) {
        addOtherLinkBtn.addEventListener("click", function () {
            const row = document.createElement("div");
            row.className = "cms-dynamic-row";
            row.innerHTML =
                '<input type="text" name="other_label[]" placeholder="Platform (e.g. Kaggle)">' +
                '<input type="url" name="other_url[]" placeholder="https://...">' +
                '<input type="text" name="other_subtitle[]" placeholder="Short description">' +
                '<button type="button" class="cms-btn cms-btn-danger cms-btn-sm remove-dynamic-row">Remove</button>';
            otherLinksList.appendChild(row);
        });
    }

    const addFooterLinkBtn = document.getElementById("add-footer-link");
    const footerLinksList = document.getElementById("footer-links-list");
    if (addFooterLinkBtn && footerLinksList) {
        addFooterLinkBtn.addEventListener("click", function () {
            const row = document.createElement("div");
            row.className = "cms-dynamic-row-2";
            row.innerHTML =
                '<input type="text" name="footer_social_label[]" placeholder="Label (e.g. GitHub)">' +
                '<input type="text" name="footer_social_url[]" placeholder="https://... or mailto:...">' +
                '<button type="button" class="cms-btn cms-btn-danger cms-btn-sm remove-dynamic-row">Remove</button>';
            footerLinksList.appendChild(row);
        });
    }

    document.addEventListener("click", function (event) {
        if (event.target.classList.contains("remove-dynamic-row")) {
            const row = event.target.parentElement;
            if (row) row.remove();
        }
    });
});
