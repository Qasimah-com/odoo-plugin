/** @odoo-module **/

import publicWidget from "@web/legacy/js/public/public_widget";
import "@website_sale/js/website_sale";

function configureWidget() {
    const holder = document.querySelector("[data-qasimha-public-key]");
    if (!holder) {
        return false;
    }
    window.qasimhaWidgetConfig = {
        publicKey: holder.dataset.qasimhaPublicKey,
        lang: holder.dataset.qasimhaLang === "en" ? "en" : "ar",
        country: "SA",
    };
    return true;
}

function boot() {
    if (configureWidget() && window.QasimhaWidget) {
        window.QasimhaWidget.refresh();
    }
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
} else {
    boot();
}

publicWidget.registry.WebsiteSale.include({
    _onChangeCombination(ev, $parent, combination) {
        this._super(...arguments);
        const badge = document.querySelector('[data-qasimha-placement="product"] qasimha-widget[type="summary"]');
        if (badge && combination && typeof combination.price === "number" && combination.price > 0) {
            badge.setAttribute("amount", combination.price.toFixed(2));
        }
    },
});
