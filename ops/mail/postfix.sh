#!/bin/bash
set -euo pipefail
: "${MX:?operator MX hostname}"
[[ "$MX" =~ ^mx\.[a-z0-9-]+(\.[a-z0-9-]+)+$ ]]
# Fresh host only. proxymap does SQLite lookups outside the smtpd chroot.
postconf -e "myhostname = $MX" 'mydestination = localhost' 'inet_protocols = ipv4' 'inet_interfaces = all'  'mynetworks = 127.0.0.0/8' 'smtpd_relay_restrictions = reject_unauth_destination'  'relay_domains =' 'virtual_alias_maps =' 'virtual_mailbox_domains = proxy:sqlite:/etc/postfix/odb-domains.cf'  'virtual_mailbox_maps = proxy:sqlite:/etc/postfix/odb-addresses.cf' 'virtual_transport = lmtp:unix:private/odb-lmtp'  'smtpd_reject_unlisted_recipient = yes' 'disable_vrfy_command = yes' 'smtpd_sasl_auth_enable = no'  'smtpd_tls_security_level = may' 'smtpd_tls_auth_only = yes' 'smtp_tls_security_level = may'  'smtpd_tls_cert_file = /etc/odb-mail/tls/fullchain.pem' 'smtpd_tls_key_file = /etc/odb-mail/tls/privkey.pem'  'smtpd_tls_mandatory_protocols = >=TLSv1.2' 'smtpd_sasl_type = dovecot' 'smtpd_sasl_path = private/odb-auth'  'smtpd_sender_login_maps = proxy:sqlite:/etc/postfix/odb-addresses.cf' 'smtpd_sasl_security_options = noanonymous'  'smtpd_milters = inet:127.0.0.1:11332' 'milter_default_action = tempfail' 'milter_protocol = 6'  'milter_mail_macros = i {mail_addr} {client_addr} {auth_authen} {auth_type} {auth_author}'  'authorized_submit_users = root' 'message_size_limit = 26214400' 'smtpd_recipient_limit = 50'
postconf -M 'submission/inet=submission inet n - n - - smtpd'
postconf -P 'submission/inet/smtpd_tls_security_level=encrypt' 'submission/inet/smtpd_sasl_auth_enable=yes'  'submission/inet/smtpd_relay_restrictions=permit_sasl_authenticated,reject'  'submission/inet/smtpd_recipient_restrictions=permit_sasl_authenticated,reject'  'submission/inet/smtpd_sender_restrictions=reject_non_fqdn_sender,reject_authenticated_sender_login_mismatch'  'submission/inet/milter_macro_daemon_name=ORIGINATING' 'submission/inet/smtpd_client_message_rate_limit=30'  'submission/inet/smtpd_client_recipient_rate_limit=100' 'submission/inet/smtpd_client_event_limit_exceptions='
# Route required infrastructure contacts, but no wildcard alias or relay.
: "${OPS_CONTACT:?an operator-controlled deliverable external address}"
[[ "$OPS_CONTACT" =~ ^[a-zA-Z0-9._+-]+@[a-zA-Z0-9.-]+$ && "${OPS_CONTACT#*@}" != "$MX" ]]
printf 'postmaster@%s %s\nabuse@%s %s\n' "$MX" "$OPS_CONTACT" "$MX" "$OPS_CONTACT" > /etc/postfix/odb-operator
postmap /etc/postfix/odb-operator
postconf -e "virtual_alias_domains = $MX" 'virtual_alias_maps = hash:/etc/postfix/odb-operator'
postfix check
