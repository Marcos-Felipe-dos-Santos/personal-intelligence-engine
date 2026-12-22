-- PIE — Migration 011: a private message can cover the one that follows it.
--
-- Telegram splits long texts and only the first part has "privado:"; people also
-- send "privado:" alone and then the text. Until this time (Unix seconds, on the
-- channel's clock) the next message is private. Stored so a restart keeps it.
ALTER TABLE channel_state ADD COLUMN private_until INTEGER;
