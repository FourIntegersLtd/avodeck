-- 0515 write (slice E): fill has_words for opinions saved before 0514 (R3-04). The body is sealed, so SQL
-- cannot read it, but its length is the text's plus 29 bytes (1 version, 12 nonce, 16 tag; core/crypto.py):
-- exactly 29 is an empty box. A box holding only blank space or a clipping line still counts as words until
-- it is saved again. The person triggers are off so no opinion gets a new version or history row for this.

set role app_migrator;

alter table app.opinions disable trigger opinions_guard;
alter table app.opinions disable trigger opinions_history;

update app.opinions set has_words = octet_length(body) > 29 where has_words is null;

alter table app.opinions enable trigger opinions_guard;
alter table app.opinions enable trigger opinions_history;

reset role;
