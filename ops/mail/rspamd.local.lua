-- A Roundcube setting is not authorization: also *** header From on authenticated SMTP.
rspamd_config:register_symbol({
  name = 'ODB_AUTH_FROM', type = 'prefilter', priority = 20,
  callback = function(task)
    local user = task:get_user()
    if not user or user == '' then return end
    local from = task:get_from('mime') or {}
    if #from ~= 1 or not from[1].addr or from[1].addr:lower() ~= user:lower() then
      task:set_pre_result('reject', 'Use the authenticated mailbox in From', 'opendevbase')
    end
  end
})
