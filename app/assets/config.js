// Which Supabase project the CRM uses.
// The publishable key is meant to be public (it ships to every browser). What protects the data is the
// database's own rules in crm/migrations/: only signed-in team members can read or change anything.
// Find it in Supabase > Project Settings > API Keys > "Publishable key" (starts with sb_publishable_).
window.CRM_CONFIG = {
  url: "https://hglwyxncybdgzelukjgd.supabase.co",
  key: "sb_publishable_wPSQvUIL0XHuQ_76bZ9D4w_EjtKFwBR",
};
