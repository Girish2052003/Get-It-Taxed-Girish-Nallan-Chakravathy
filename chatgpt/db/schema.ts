import { sqliteTable, text, integer, index } from 'drizzle-orm/sqlite-core'

export const sessions = sqliteTable('sessions', {
  owner: text('owner').primaryKey(),
  sid: text('sid').notNull(),
  seen: integer('seen').notNull(),
  version: text('version').notNull(),
})
export const messages = sqliteTable('messages', {
  id: text('id').primaryKey(),
  owner: text('owner').notNull(),
  sid: text('sid').notNull(),
  state: text('state').notNull(),
  expires: integer('expires').notNull(),
  body: text('body').notNull(),
}, t => [index('user_queue').on(t.owner,t.sid,t.state),index('expire_queue').on(t.expires)])
