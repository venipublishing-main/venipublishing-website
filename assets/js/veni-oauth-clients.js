// Public registration for the primary Veni Account project.
window.VENI_OAUTH_ALLOWED_CLIENTS = Object.freeze([{
  app: "reserve-staging",
  clientId: "708f2b73-1c2c-4565-bf94-4325c4af0d31",
  label: "Veni Reserve staging",
  redirectUris: ["https://vf-reserve-stg.veni-reserve.workers.dev/auth/veni/callback"],
  allowedScopes: ["email"]
}, {
  "app": "performance-staging",
  "clientId": "__FRESH_PERFORMANCE_STAGING_CLIENT_UUID__",
  "label": "Veni Performance staging",
  "redirectUris": [
    "https://vf-performance-stg.veni-reserve.workers.dev/auth/veni/callback"
  ],
  "allowedScopes": [
    "email"
  ]
}]);
