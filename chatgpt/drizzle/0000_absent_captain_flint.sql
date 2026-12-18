CREATE TABLE `messages` (
	`id` text PRIMARY KEY NOT NULL,
	`owner` text NOT NULL,
	`sid` text NOT NULL,
	`state` text NOT NULL,
	`expires` integer NOT NULL,
	`body` text NOT NULL
);
--> statement-breakpoint
CREATE INDEX `user_queue` ON `messages` (`owner`,`sid`,`state`);--> statement-breakpoint
CREATE INDEX `expire_queue` ON `messages` (`expires`);--> statement-breakpoint
CREATE TABLE `sessions` (
	`owner` text PRIMARY KEY NOT NULL,
	`sid` text NOT NULL,
	`seen` integer NOT NULL,
	`version` text NOT NULL
);
