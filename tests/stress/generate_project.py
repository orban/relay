#!/usr/bin/env python3
"""Generate a realistic multi-file Python project for relay stress testing.

Creates a fake web application with models, services, routes, utils, and tests.
Each file is 80-150 lines of realistic code with intentional issues to refactor.
The goal is to produce enough material that an agent reading and modifying all
files will burn through context and trigger multiple compactions.

Usage:
    python3 tests/stress/generate_project.py [target_dir]

Default target: /tmp/relay-stress-test
"""

import sys
import textwrap
from pathlib import Path

DEFAULT_TARGET = "/tmp/relay-stress-test"


# --- Model files ---

MODELS = {
    "user.py": textwrap.dedent('''\
        """User model with authentication logic."""

        import hashlib
        import re
        import secrets
        from datetime import datetime, timedelta


        class UserValidationError(Exception):
            pass


        class User:
            """User entity with inline validation and auth logic."""

            def __init__(self, id, username, email, password_hash, role="member",
                         created_at=None, last_login=None, is_active=True,
                         failed_attempts=0, locked_until=None):
                self.id = id
                self.username = username
                self.email = email
                self.password_hash = password_hash
                self.role = role
                self.created_at = created_at or datetime.now()
                self.last_login = last_login
                self.is_active = is_active
                self.failed_attempts = failed_attempts
                self.locked_until = locked_until
                self._token = None

            def validate(self):
                """Validate user fields. Returns list of errors."""
                errors = []
                if not self.username or len(self.username) < 3:
                    errors.append("Username must be at least 3 characters")
                if len(self.username) > 50:
                    errors.append("Username must be at most 50 characters")
                if not re.match(r"^[a-zA-Z0-9_]+$", self.username or ""):
                    errors.append("Username can only contain letters, numbers, underscores")
                if not self.email or "@" not in self.email:
                    errors.append("Invalid email address")
                if not re.match(r"^[^@]+@[^@]+\\.[^@]+$", self.email or ""):
                    errors.append("Email format is invalid")
                if self.role not in ("admin", "moderator", "member", "guest"):
                    errors.append(f"Invalid role: {self.role}")
                return errors

            def check_password(self, password):
                """Check password against stored hash."""
                if self.locked_until and datetime.now() < self.locked_until:
                    raise UserValidationError("Account is locked")
                hashed = hashlib.sha256(password.encode()).hexdigest()
                if hashed != self.password_hash:
                    self.failed_attempts += 1
                    if self.failed_attempts >= 5:
                        self.locked_until = datetime.now() + timedelta(minutes=30)
                    return False
                self.failed_attempts = 0
                self.locked_until = None
                self.last_login = datetime.now()
                return True

            def generate_token(self):
                """Generate an auth token."""
                self._token = secrets.token_hex(32)
                return self._token

            def verify_token(self, token):
                """Verify an auth token."""
                return self._token is not None and self._token == token

            def to_dict(self):
                """Serialize to dictionary."""
                return {
                    "id": self.id,
                    "username": self.username,
                    "email": self.email,
                    "role": self.role,
                    "created_at": self.created_at.isoformat() if self.created_at else None,
                    "last_login": self.last_login.isoformat() if self.last_login else None,
                    "is_active": self.is_active,
                }

            def has_permission(self, permission):
                """Check if user has a specific permission."""
                perms = {
                    "admin": ["read", "write", "delete", "manage_users", "manage_roles", "view_logs"],
                    "moderator": ["read", "write", "delete", "view_logs"],
                    "member": ["read", "write"],
                    "guest": ["read"],
                }
                return permission in perms.get(self.role, [])

            def promote(self, new_role):
                """Promote user to a new role."""
                hierarchy = ["guest", "member", "moderator", "admin"]
                if new_role not in hierarchy:
                    raise UserValidationError(f"Invalid role: {new_role}")
                current_idx = hierarchy.index(self.role)
                new_idx = hierarchy.index(new_role)
                if new_idx <= current_idx:
                    raise UserValidationError("Can only promote to a higher role")
                self.role = new_role

            def __repr__(self):
                return f"User(id={self.id}, username={self.username!r}, role={self.role})"
    '''),

    "post.py": textwrap.dedent('''\
        """Post model with content management logic."""

        import re
        from datetime import datetime


        class PostValidationError(Exception):
            pass


        class Post:
            """Blog post with inline validation and rendering."""

            ALLOWED_STATUSES = ("draft", "published", "archived", "deleted")
            MAX_TITLE_LENGTH = 200
            MAX_BODY_LENGTH = 50000
            MAX_TAGS = 10

            def __init__(self, id, title, body, author_id, status="draft",
                         created_at=None, updated_at=None, published_at=None,
                         tags=None, slug=None, view_count=0, like_count=0):
                self.id = id
                self.title = title
                self.body = body
                self.author_id = author_id
                self.status = status
                self.created_at = created_at or datetime.now()
                self.updated_at = updated_at
                self.published_at = published_at
                self.tags = tags or []
                self.slug = slug or self._generate_slug()
                self.view_count = view_count
                self.like_count = like_count

            def _generate_slug(self):
                """Generate URL slug from title."""
                slug = self.title.lower()
                slug = re.sub(r"[^a-z0-9\\s-]", "", slug)
                slug = re.sub(r"[\\s-]+", "-", slug)
                slug = slug.strip("-")
                return slug[:100]

            def validate(self):
                """Validate post fields."""
                errors = []
                if not self.title or len(self.title.strip()) == 0:
                    errors.append("Title is required")
                if len(self.title) > self.MAX_TITLE_LENGTH:
                    errors.append(f"Title must be at most {self.MAX_TITLE_LENGTH} characters")
                if not self.body or len(self.body.strip()) == 0:
                    errors.append("Body is required")
                if len(self.body) > self.MAX_BODY_LENGTH:
                    errors.append(f"Body must be at most {self.MAX_BODY_LENGTH} characters")
                if self.status not in self.ALLOWED_STATUSES:
                    errors.append(f"Invalid status: {self.status}")
                if len(self.tags) > self.MAX_TAGS:
                    errors.append(f"Maximum {self.MAX_TAGS} tags allowed")
                for tag in self.tags:
                    if not re.match(r"^[a-z0-9-]+$", tag):
                        errors.append(f"Invalid tag: {tag}")
                return errors

            def publish(self):
                """Publish the post."""
                if self.status == "deleted":
                    raise PostValidationError("Cannot publish a deleted post")
                errors = self.validate()
                if errors:
                    raise PostValidationError(f"Validation failed: {errors}")
                self.status = "published"
                self.published_at = datetime.now()
                self.updated_at = datetime.now()

            def archive(self):
                """Archive the post."""
                if self.status != "published":
                    raise PostValidationError("Can only archive published posts")
                self.status = "archived"
                self.updated_at = datetime.now()

            def delete(self):
                """Soft delete the post."""
                self.status = "deleted"
                self.updated_at = datetime.now()

            def add_tag(self, tag):
                """Add a tag to the post."""
                tag = tag.lower().strip()
                if not re.match(r"^[a-z0-9-]+$", tag):
                    raise PostValidationError(f"Invalid tag format: {tag}")
                if len(self.tags) >= self.MAX_TAGS:
                    raise PostValidationError(f"Maximum {self.MAX_TAGS} tags")
                if tag not in self.tags:
                    self.tags.append(tag)

            def remove_tag(self, tag):
                """Remove a tag from the post."""
                if tag in self.tags:
                    self.tags.remove(tag)

            def record_view(self):
                """Increment view count."""
                self.view_count += 1

            def record_like(self):
                """Increment like count."""
                self.like_count += 1

            def word_count(self):
                """Count words in body."""
                return len(self.body.split())

            def reading_time_minutes(self):
                """Estimate reading time (average 200 words per minute)."""
                return max(1, self.word_count() // 200)

            def excerpt(self, length=200):
                """Generate an excerpt from the body."""
                if len(self.body) <= length:
                    return self.body
                return self.body[:length].rsplit(" ", 1)[0] + "..."

            def to_dict(self):
                return {
                    "id": self.id,
                    "title": self.title,
                    "body": self.body,
                    "author_id": self.author_id,
                    "status": self.status,
                    "slug": self.slug,
                    "tags": self.tags,
                    "view_count": self.view_count,
                    "like_count": self.like_count,
                    "word_count": self.word_count(),
                    "reading_time": self.reading_time_minutes(),
                    "created_at": self.created_at.isoformat(),
                    "updated_at": self.updated_at.isoformat() if self.updated_at else None,
                    "published_at": self.published_at.isoformat() if self.published_at else None,
                }
    '''),

    "comment.py": textwrap.dedent('''\
        """Comment model with moderation logic."""

        import re
        from datetime import datetime


        class CommentValidationError(Exception):
            pass


        SPAM_PATTERNS = [
            r"buy now",
            r"click here",
            r"free money",
            r"\\$\\$\\$",
            r"bit\\.ly/",
            r"tinyurl\\.com/",
            r"casino",
            r"viagra",
        ]


        class Comment:
            """Comment with inline spam detection and moderation."""

            MAX_BODY_LENGTH = 5000

            def __init__(self, id, post_id, author_id, body, parent_id=None,
                         created_at=None, updated_at=None, is_approved=False,
                         is_flagged=False, flag_reason=None, upvotes=0, downvotes=0):
                self.id = id
                self.post_id = post_id
                self.author_id = author_id
                self.body = body
                self.parent_id = parent_id
                self.created_at = created_at or datetime.now()
                self.updated_at = updated_at
                self.is_approved = is_approved
                self.is_flagged = is_flagged
                self.flag_reason = flag_reason
                self.upvotes = upvotes
                self.downvotes = downvotes

            def validate(self):
                errors = []
                if not self.body or len(self.body.strip()) == 0:
                    errors.append("Comment body is required")
                if len(self.body) > self.MAX_BODY_LENGTH:
                    errors.append(f"Comment must be at most {self.MAX_BODY_LENGTH} characters")
                return errors

            def check_spam(self):
                """Check comment for spam patterns. Returns True if spam detected."""
                body_lower = self.body.lower()
                for pattern in SPAM_PATTERNS:
                    if re.search(pattern, body_lower):
                        self.is_flagged = True
                        self.flag_reason = f"Matched spam pattern: {pattern}"
                        return True
                # Check for excessive links
                link_count = len(re.findall(r"https?://", self.body))
                if link_count > 3:
                    self.is_flagged = True
                    self.flag_reason = f"Excessive links: {link_count}"
                    return True
                # Check for ALL CAPS abuse
                words = self.body.split()
                caps_words = sum(1 for w in words if w.isupper() and len(w) > 2)
                if len(words) > 5 and caps_words / len(words) > 0.5:
                    self.is_flagged = True
                    self.flag_reason = "Excessive capitalization"
                    return True
                return False

            def approve(self):
                self.is_approved = True
                self.is_flagged = False
                self.flag_reason = None

            def reject(self, reason="Rejected by moderator"):
                self.is_approved = False
                self.is_flagged = True
                self.flag_reason = reason

            def upvote(self):
                self.upvotes += 1

            def downvote(self):
                self.downvotes += 1

            def score(self):
                return self.upvotes - self.downvotes

            def is_controversial(self):
                total = self.upvotes + self.downvotes
                if total < 10:
                    return False
                ratio = min(self.upvotes, self.downvotes) / max(self.upvotes, self.downvotes)
                return ratio > 0.4

            def to_dict(self):
                return {
                    "id": self.id,
                    "post_id": self.post_id,
                    "author_id": self.author_id,
                    "body": self.body,
                    "parent_id": self.parent_id,
                    "is_approved": self.is_approved,
                    "is_flagged": self.is_flagged,
                    "flag_reason": self.flag_reason,
                    "score": self.score(),
                    "created_at": self.created_at.isoformat(),
                    "updated_at": self.updated_at.isoformat() if self.updated_at else None,
                }
    '''),
}


# --- Service files ---

SERVICES = {
    "user_service.py": textwrap.dedent('''\
        """User service with business logic."""

        import hashlib
        from datetime import datetime


        class UserService:
            """Handles user CRUD and authentication business logic."""

            def __init__(self, db):
                self.db = db
                self._cache = {}

            def create_user(self, username, email, password, role="member"):
                """Create a new user."""
                # Check uniqueness
                existing = self.db.find_user_by_username(username)
                if existing:
                    return {"error": "Username already taken"}
                existing = self.db.find_user_by_email(email)
                if existing:
                    return {"error": "Email already registered"}

                # Hash password
                password_hash = hashlib.sha256(password.encode()).hexdigest()

                # Validate password strength
                if len(password) < 8:
                    return {"error": "Password must be at least 8 characters"}
                if not any(c.isupper() for c in password):
                    return {"error": "Password must contain uppercase letter"}
                if not any(c.isdigit() for c in password):
                    return {"error": "Password must contain a digit"}

                user = self.db.create_user(
                    username=username,
                    email=email,
                    password_hash=password_hash,
                    role=role,
                )
                errors = user.validate()
                if errors:
                    return {"error": errors}
                self.db.save(user)
                return {"user": user.to_dict()}

            def authenticate(self, username, password):
                """Authenticate a user."""
                user = self.db.find_user_by_username(username)
                if not user:
                    return {"error": "Invalid credentials"}
                if not user.is_active:
                    return {"error": "Account is deactivated"}
                try:
                    if not user.check_password(password):
                        self.db.save(user)
                        return {"error": "Invalid credentials"}
                except Exception as e:
                    return {"error": str(e)}
                token = user.generate_token()
                self.db.save(user)
                self._cache[token] = user
                return {"token": token, "user": user.to_dict()}

            def get_user(self, user_id):
                """Get user by ID."""
                user = self.db.find_user_by_id(user_id)
                if not user:
                    return {"error": "User not found"}
                return {"user": user.to_dict()}

            def update_user(self, user_id, **kwargs):
                """Update user fields."""
                user = self.db.find_user_by_id(user_id)
                if not user:
                    return {"error": "User not found"}
                for key, value in kwargs.items():
                    if hasattr(user, key) and key not in ("id", "password_hash"):
                        setattr(user, key, value)
                errors = user.validate()
                if errors:
                    return {"error": errors}
                self.db.save(user)
                return {"user": user.to_dict()}

            def delete_user(self, user_id):
                """Soft delete a user."""
                user = self.db.find_user_by_id(user_id)
                if not user:
                    return {"error": "User not found"}
                user.is_active = False
                self.db.save(user)
                return {"success": True}

            def list_users(self, page=1, per_page=20, role=None):
                """List users with pagination."""
                users = self.db.list_users(role=role)
                start = (page - 1) * per_page
                end = start + per_page
                page_users = users[start:end]
                return {
                    "users": [u.to_dict() for u in page_users],
                    "total": len(users),
                    "page": page,
                    "per_page": per_page,
                    "pages": (len(users) + per_page - 1) // per_page,
                }

            def change_password(self, user_id, old_password, new_password):
                """Change user password."""
                user = self.db.find_user_by_id(user_id)
                if not user:
                    return {"error": "User not found"}
                if not user.check_password(old_password):
                    return {"error": "Current password is incorrect"}
                if len(new_password) < 8:
                    return {"error": "New password must be at least 8 characters"}
                user.password_hash = hashlib.sha256(new_password.encode()).hexdigest()
                user.failed_attempts = 0
                user.locked_until = None
                self.db.save(user)
                return {"success": True}

            def promote_user(self, admin_id, target_id, new_role):
                """Promote a user (admin only)."""
                admin = self.db.find_user_by_id(admin_id)
                if not admin or admin.role != "admin":
                    return {"error": "Only admins can promote users"}
                target = self.db.find_user_by_id(target_id)
                if not target:
                    return {"error": "Target user not found"}
                try:
                    target.promote(new_role)
                except Exception as e:
                    return {"error": str(e)}
                self.db.save(target)
                return {"user": target.to_dict()}
    '''),

    "post_service.py": textwrap.dedent('''\
        """Post service with content management logic."""

        from datetime import datetime


        class PostService:
            """Handles post CRUD and content management."""

            def __init__(self, db):
                self.db = db

            def create_post(self, author_id, title, body, tags=None):
                """Create a new post."""
                user = self.db.find_user_by_id(author_id)
                if not user:
                    return {"error": "Author not found"}
                if not user.has_permission("write"):
                    return {"error": "No permission to create posts"}

                post = self.db.create_post(
                    title=title,
                    body=body,
                    author_id=author_id,
                    tags=tags or [],
                )
                errors = post.validate()
                if errors:
                    return {"error": errors}
                self.db.save(post)
                return {"post": post.to_dict()}

            def get_post(self, post_id, viewer_id=None):
                """Get a post by ID, optionally recording a view."""
                post = self.db.find_post_by_id(post_id)
                if not post:
                    return {"error": "Post not found"}
                if post.status == "deleted":
                    return {"error": "Post not found"}
                if post.status == "draft":
                    if not viewer_id or post.author_id != viewer_id:
                        return {"error": "Post not found"}
                if viewer_id and viewer_id != post.author_id:
                    post.record_view()
                    self.db.save(post)
                return {"post": post.to_dict()}

            def update_post(self, post_id, editor_id, **kwargs):
                """Update a post."""
                post = self.db.find_post_by_id(post_id)
                if not post:
                    return {"error": "Post not found"}
                user = self.db.find_user_by_id(editor_id)
                if not user:
                    return {"error": "Editor not found"}
                if post.author_id != editor_id and not user.has_permission("manage_users"):
                    return {"error": "No permission to edit this post"}

                for key, value in kwargs.items():
                    if hasattr(post, key) and key not in ("id", "author_id", "created_at"):
                        setattr(post, key, value)
                post.updated_at = datetime.now()
                errors = post.validate()
                if errors:
                    return {"error": errors}
                self.db.save(post)
                return {"post": post.to_dict()}

            def publish_post(self, post_id, publisher_id):
                """Publish a draft post."""
                post = self.db.find_post_by_id(post_id)
                if not post:
                    return {"error": "Post not found"}
                user = self.db.find_user_by_id(publisher_id)
                if not user:
                    return {"error": "Publisher not found"}
                if post.author_id != publisher_id and not user.has_permission("manage_users"):
                    return {"error": "No permission to publish this post"}
                try:
                    post.publish()
                except Exception as e:
                    return {"error": str(e)}
                self.db.save(post)
                return {"post": post.to_dict()}

            def delete_post(self, post_id, deleter_id):
                """Soft delete a post."""
                post = self.db.find_post_by_id(post_id)
                if not post:
                    return {"error": "Post not found"}
                user = self.db.find_user_by_id(deleter_id)
                if not user:
                    return {"error": "User not found"}
                if post.author_id != deleter_id and not user.has_permission("delete"):
                    return {"error": "No permission to delete this post"}
                post.delete()
                self.db.save(post)
                return {"success": True}

            def list_posts(self, page=1, per_page=20, status="published", tag=None):
                """List posts with pagination and filtering."""
                posts = self.db.list_posts(status=status, tag=tag)
                start = (page - 1) * per_page
                end = start + per_page
                page_posts = posts[start:end]
                return {
                    "posts": [p.to_dict() for p in page_posts],
                    "total": len(posts),
                    "page": page,
                    "per_page": per_page,
                }

            def like_post(self, post_id, user_id):
                """Like a post."""
                post = self.db.find_post_by_id(post_id)
                if not post:
                    return {"error": "Post not found"}
                if post.status != "published":
                    return {"error": "Can only like published posts"}
                post.record_like()
                self.db.save(post)
                return {"likes": post.like_count}

            def search_posts(self, query, page=1, per_page=20):
                """Search posts by title or body."""
                posts = self.db.search_posts(query)
                start = (page - 1) * per_page
                end = start + per_page
                return {
                    "posts": [p.to_dict() for p in posts[start:end]],
                    "total": len(posts),
                    "page": page,
                }
    '''),

    "comment_service.py": textwrap.dedent('''\
        """Comment service with moderation logic."""

        from datetime import datetime


        class CommentService:
            """Handles comment CRUD and moderation."""

            def __init__(self, db, spam_threshold=0.7):
                self.db = db
                self.spam_threshold = spam_threshold

            def create_comment(self, post_id, author_id, body, parent_id=None):
                """Create a comment on a post."""
                post = self.db.find_post_by_id(post_id)
                if not post:
                    return {"error": "Post not found"}
                if post.status != "published":
                    return {"error": "Cannot comment on non-published posts"}

                user = self.db.find_user_by_id(author_id)
                if not user:
                    return {"error": "Author not found"}
                if not user.has_permission("write"):
                    return {"error": "No permission to comment"}

                if parent_id:
                    parent = self.db.find_comment_by_id(parent_id)
                    if not parent or parent.post_id != post_id:
                        return {"error": "Parent comment not found"}

                comment = self.db.create_comment(
                    post_id=post_id,
                    author_id=author_id,
                    body=body,
                    parent_id=parent_id,
                )
                errors = comment.validate()
                if errors:
                    return {"error": errors}

                # Auto-approve if user is moderator or admin
                if user.has_permission("delete"):
                    comment.approve()
                elif comment.check_spam():
                    pass  # Already flagged by check_spam
                else:
                    comment.approve()  # Auto-approve clean comments

                self.db.save(comment)
                return {"comment": comment.to_dict()}

            def get_comments(self, post_id, page=1, per_page=50, include_flagged=False):
                """Get comments for a post."""
                comments = self.db.list_comments(post_id=post_id)
                if not include_flagged:
                    comments = [c for c in comments if c.is_approved]
                start = (page - 1) * per_page
                end = start + per_page
                return {
                    "comments": [c.to_dict() for c in comments[start:end]],
                    "total": len(comments),
                    "page": page,
                }

            def moderate_comment(self, comment_id, moderator_id, action, reason=None):
                """Approve or reject a comment."""
                user = self.db.find_user_by_id(moderator_id)
                if not user or not user.has_permission("delete"):
                    return {"error": "No moderation permission"}

                comment = self.db.find_comment_by_id(comment_id)
                if not comment:
                    return {"error": "Comment not found"}

                if action == "approve":
                    comment.approve()
                elif action == "reject":
                    comment.reject(reason or "Rejected by moderator")
                else:
                    return {"error": f"Unknown action: {action}"}

                self.db.save(comment)
                return {"comment": comment.to_dict()}

            def vote_comment(self, comment_id, user_id, direction):
                """Upvote or downvote a comment."""
                comment = self.db.find_comment_by_id(comment_id)
                if not comment:
                    return {"error": "Comment not found"}
                if not comment.is_approved:
                    return {"error": "Cannot vote on unapproved comments"}

                if direction == "up":
                    comment.upvote()
                elif direction == "down":
                    comment.downvote()
                else:
                    return {"error": f"Invalid direction: {direction}"}

                self.db.save(comment)
                return {"score": comment.score(), "controversial": comment.is_controversial()}

            def get_flagged_comments(self, page=1, per_page=50):
                """Get all flagged comments for moderation queue."""
                flagged = self.db.list_flagged_comments()
                start = (page - 1) * per_page
                end = start + per_page
                return {
                    "comments": [c.to_dict() for c in flagged[start:end]],
                    "total": len(flagged),
                    "page": page,
                }
    '''),

    "notification_service.py": textwrap.dedent('''\
        """Notification service for user alerts."""

        from datetime import datetime


        class Notification:
            def __init__(self, id, user_id, type, message, data=None,
                         is_read=False, created_at=None):
                self.id = id
                self.user_id = user_id
                self.type = type
                self.message = message
                self.data = data or {}
                self.is_read = is_read
                self.created_at = created_at or datetime.now()

            def mark_read(self):
                self.is_read = True

            def to_dict(self):
                return {
                    "id": self.id,
                    "user_id": self.user_id,
                    "type": self.type,
                    "message": self.message,
                    "data": self.data,
                    "is_read": self.is_read,
                    "created_at": self.created_at.isoformat(),
                }


        class NotificationService:
            """Handles notification creation and delivery."""

            TYPES = ("comment", "like", "mention", "follow", "system")

            def __init__(self, db):
                self.db = db

            def notify(self, user_id, type, message, data=None):
                if type not in self.TYPES:
                    return {"error": f"Invalid type: {type}"}
                notif = Notification(
                    id=self.db.next_id(),
                    user_id=user_id,
                    type=type,
                    message=message,
                    data=data,
                )
                self.db.save_notification(notif)
                return {"notification": notif.to_dict()}

            def get_notifications(self, user_id, unread_only=False, page=1, per_page=20):
                notifs = self.db.list_notifications(user_id)
                if unread_only:
                    notifs = [n for n in notifs if not n.is_read]
                start = (page - 1) * per_page
                end = start + per_page
                return {
                    "notifications": [n.to_dict() for n in notifs[start:end]],
                    "total": len(notifs),
                    "unread": sum(1 for n in notifs if not n.is_read),
                }

            def mark_read(self, notification_id, user_id):
                notif = self.db.find_notification_by_id(notification_id)
                if not notif:
                    return {"error": "Notification not found"}
                if notif.user_id != user_id:
                    return {"error": "Not your notification"}
                notif.mark_read()
                self.db.save_notification(notif)
                return {"success": True}

            def mark_all_read(self, user_id):
                notifs = self.db.list_notifications(user_id)
                count = 0
                for n in notifs:
                    if not n.is_read:
                        n.mark_read()
                        self.db.save_notification(n)
                        count += 1
                return {"marked": count}

            def notify_on_comment(self, post, comment):
                """Send notification when someone comments on a post."""
                if comment.author_id != post.author_id:
                    self.notify(
                        post.author_id,
                        "comment",
                        f"New comment on your post: {post.title}",
                        {"post_id": post.id, "comment_id": comment.id},
                    )
                # Notify parent comment author on reply
                if comment.parent_id:
                    parent = self.db.find_comment_by_id(comment.parent_id)
                    if parent and parent.author_id != comment.author_id:
                        self.notify(
                            parent.author_id,
                            "comment",
                            f"Reply to your comment on: {post.title}",
                            {"post_id": post.id, "comment_id": comment.id},
                        )

            def notify_on_like(self, post, liker_id):
                """Send notification when someone likes a post."""
                if liker_id != post.author_id:
                    liker = self.db.find_user_by_id(liker_id)
                    name = liker.username if liker else "Someone"
                    self.notify(
                        post.author_id,
                        "like",
                        f"{name} liked your post: {post.title}",
                        {"post_id": post.id, "user_id": liker_id},
                    )
    '''),
}


# --- Route files ---

ROUTES = {
    "user_routes.py": textwrap.dedent('''\
        """User API routes."""


        class UserRoutes:
            """REST endpoints for user management."""

            def __init__(self, user_service):
                self.service = user_service

            def register(self, request):
                """POST /api/users/register"""
                username = request.get("username")
                email = request.get("email")
                password = request.get("password")
                if not all([username, email, password]):
                    return {"status": 400, "body": {"error": "Missing required fields"}}
                result = self.service.create_user(username, email, password)
                if "error" in result:
                    return {"status": 400, "body": result}
                return {"status": 201, "body": result}

            def login(self, request):
                """POST /api/users/login"""
                username = request.get("username")
                password = request.get("password")
                if not all([username, password]):
                    return {"status": 400, "body": {"error": "Missing credentials"}}
                result = self.service.authenticate(username, password)
                if "error" in result:
                    return {"status": 401, "body": result}
                return {"status": 200, "body": result}

            def get_profile(self, request):
                """GET /api/users/:id"""
                user_id = request.get("user_id")
                result = self.service.get_user(user_id)
                if "error" in result:
                    return {"status": 404, "body": result}
                return {"status": 200, "body": result}

            def update_profile(self, request):
                """PUT /api/users/:id"""
                user_id = request.get("user_id")
                auth_user = request.get("auth_user_id")
                if user_id != auth_user:
                    return {"status": 403, "body": {"error": "Cannot edit other profiles"}}
                updates = {k: v for k, v in request.items()
                           if k not in ("user_id", "auth_user_id")}
                result = self.service.update_user(user_id, **updates)
                if "error" in result:
                    return {"status": 400, "body": result}
                return {"status": 200, "body": result}

            def change_password(self, request):
                """PUT /api/users/:id/password"""
                user_id = request.get("user_id")
                old_pw = request.get("old_password")
                new_pw = request.get("new_password")
                if not all([old_pw, new_pw]):
                    return {"status": 400, "body": {"error": "Missing passwords"}}
                result = self.service.change_password(user_id, old_pw, new_pw)
                if "error" in result:
                    return {"status": 400, "body": result}
                return {"status": 200, "body": result}

            def list_users(self, request):
                """GET /api/users"""
                page = request.get("page", 1)
                per_page = request.get("per_page", 20)
                role = request.get("role")
                return {"status": 200, "body": self.service.list_users(page, per_page, role)}
    '''),

    "post_routes.py": textwrap.dedent('''\
        """Post API routes."""


        class PostRoutes:
            """REST endpoints for post management."""

            def __init__(self, post_service):
                self.service = post_service

            def create(self, request):
                """POST /api/posts"""
                author_id = request.get("auth_user_id")
                title = request.get("title")
                body = request.get("body")
                tags = request.get("tags", [])
                if not all([title, body]):
                    return {"status": 400, "body": {"error": "Title and body required"}}
                result = self.service.create_post(author_id, title, body, tags)
                if "error" in result:
                    return {"status": 400, "body": result}
                return {"status": 201, "body": result}

            def get(self, request):
                """GET /api/posts/:id"""
                post_id = request.get("post_id")
                viewer_id = request.get("auth_user_id")
                result = self.service.get_post(post_id, viewer_id)
                if "error" in result:
                    return {"status": 404, "body": result}
                return {"status": 200, "body": result}

            def update(self, request):
                """PUT /api/posts/:id"""
                post_id = request.get("post_id")
                editor_id = request.get("auth_user_id")
                updates = {k: v for k, v in request.items()
                           if k not in ("post_id", "auth_user_id")}
                result = self.service.update_post(post_id, editor_id, **updates)
                if "error" in result:
                    return {"status": 400, "body": result}
                return {"status": 200, "body": result}

            def publish(self, request):
                """POST /api/posts/:id/publish"""
                post_id = request.get("post_id")
                publisher_id = request.get("auth_user_id")
                result = self.service.publish_post(post_id, publisher_id)
                if "error" in result:
                    return {"status": 400, "body": result}
                return {"status": 200, "body": result}

            def delete(self, request):
                """DELETE /api/posts/:id"""
                post_id = request.get("post_id")
                deleter_id = request.get("auth_user_id")
                result = self.service.delete_post(post_id, deleter_id)
                if "error" in result:
                    return {"status": 400, "body": result}
                return {"status": 200, "body": result}

            def list_posts(self, request):
                """GET /api/posts"""
                page = request.get("page", 1)
                per_page = request.get("per_page", 20)
                tag = request.get("tag")
                return {"status": 200, "body": self.service.list_posts(page, per_page, tag=tag)}

            def like(self, request):
                """POST /api/posts/:id/like"""
                post_id = request.get("post_id")
                user_id = request.get("auth_user_id")
                result = self.service.like_post(post_id, user_id)
                if "error" in result:
                    return {"status": 400, "body": result}
                return {"status": 200, "body": result}

            def search(self, request):
                """GET /api/posts/search"""
                query = request.get("query", "")
                page = request.get("page", 1)
                if not query:
                    return {"status": 400, "body": {"error": "Query required"}}
                return {"status": 200, "body": self.service.search_posts(query, page)}
    '''),
}


# --- Utility files ---

UTILS = {
    "validators.py": textwrap.dedent('''\
        """Shared validation utilities."""

        import re
        from datetime import datetime


        def validate_email(email):
            """Validate email format."""
            if not email:
                return False
            pattern = r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\\.[a-zA-Z]{2,}$"
            return bool(re.match(pattern, email))


        def validate_username(username):
            """Validate username format."""
            if not username:
                return False
            if len(username) < 3 or len(username) > 50:
                return False
            return bool(re.match(r"^[a-zA-Z0-9_]+$", username))


        def validate_password(password):
            """Validate password strength. Returns list of issues."""
            issues = []
            if len(password) < 8:
                issues.append("Must be at least 8 characters")
            if len(password) > 128:
                issues.append("Must be at most 128 characters")
            if not any(c.isupper() for c in password):
                issues.append("Must contain an uppercase letter")
            if not any(c.islower() for c in password):
                issues.append("Must contain a lowercase letter")
            if not any(c.isdigit() for c in password):
                issues.append("Must contain a digit")
            return issues


        def validate_slug(slug):
            """Validate URL slug format."""
            if not slug:
                return False
            return bool(re.match(r"^[a-z0-9]+(-[a-z0-9]+)*$", slug))


        def sanitize_html(text):
            """Remove HTML tags from text."""
            return re.sub(r"<[^>]+>", "", text)


        def truncate(text, length=200, suffix="..."):
            """Truncate text to length."""
            if len(text) <= length:
                return text
            return text[:length].rsplit(" ", 1)[0] + suffix


        def parse_datetime(s):
            """Parse ISO 8601 datetime string."""
            try:
                return datetime.fromisoformat(s)
            except (ValueError, TypeError):
                return None


        def format_datetime(dt, fmt="%Y-%m-%d %H:%M"):
            """Format datetime for display."""
            if not dt:
                return ""
            return dt.strftime(fmt)


        def paginate(items, page=1, per_page=20):
            """Paginate a list of items."""
            start = (page - 1) * per_page
            end = start + per_page
            return {
                "items": items[start:end],
                "total": len(items),
                "page": page,
                "per_page": per_page,
                "pages": max(1, (len(items) + per_page - 1) // per_page),
                "has_next": end < len(items),
                "has_prev": page > 1,
            }
    '''),

    "cache.py": textwrap.dedent('''\
        """Simple in-memory cache with TTL."""

        import time
        import threading


        class CacheEntry:
            def __init__(self, key, value, ttl):
                self.key = key
                self.value = value
                self.created_at = time.time()
                self.ttl = ttl
                self.hits = 0

            @property
            def expired(self):
                return time.time() - self.created_at > self.ttl


        class Cache:
            """Thread-safe in-memory cache."""

            def __init__(self, default_ttl=300, max_size=1000):
                self.default_ttl = default_ttl
                self.max_size = max_size
                self._store = {}
                self._lock = threading.Lock()
                self._stats = {"hits": 0, "misses": 0, "evictions": 0}

            def get(self, key):
                with self._lock:
                    entry = self._store.get(key)
                    if entry is None:
                        self._stats["misses"] += 1
                        return None
                    if entry.expired:
                        del self._store[key]
                        self._stats["misses"] += 1
                        return None
                    entry.hits += 1
                    self._stats["hits"] += 1
                    return entry.value

            def set(self, key, value, ttl=None):
                with self._lock:
                    if len(self._store) >= self.max_size:
                        self._evict()
                    self._store[key] = CacheEntry(key, value, ttl or self.default_ttl)

            def delete(self, key):
                with self._lock:
                    self._store.pop(key, None)

            def clear(self):
                with self._lock:
                    self._store.clear()

            def _evict(self):
                """Evict expired entries, then LRU if still full."""
                now = time.time()
                expired = [k for k, v in self._store.items() if v.expired]
                for k in expired:
                    del self._store[k]
                    self._stats["evictions"] += 1

                if len(self._store) >= self.max_size:
                    # Evict least-hit entries
                    sorted_entries = sorted(self._store.items(), key=lambda x: x[1].hits)
                    to_remove = len(self._store) - self.max_size + 1
                    for k, _ in sorted_entries[:to_remove]:
                        del self._store[k]
                        self._stats["evictions"] += 1

            @property
            def size(self):
                return len(self._store)

            @property
            def stats(self):
                return dict(self._stats)
    '''),
}


def generate(target: Path):
    """Generate the full project structure."""
    target.mkdir(parents=True, exist_ok=True)

    # Create directories
    for d in ["models", "services", "routes", "utils", "tests"]:
        (target / d).mkdir(exist_ok=True)
        (target / d / "__init__.py").write_text("")

    # Write model files
    for name, content in MODELS.items():
        (target / "models" / name).write_text(content)

    # Write service files
    for name, content in SERVICES.items():
        (target / "services" / name).write_text(content)

    # Write route files
    for name, content in ROUTES.items():
        (target / "routes" / name).write_text(content)

    # Write utility files
    for name, content in UTILS.items():
        (target / "utils" / name).write_text(content)

    # Write a top-level app.py
    (target / "app.py").write_text(textwrap.dedent('''\
        """Application entry point."""

        from services.user_service import UserService
        from services.post_service import PostService
        from services.comment_service import CommentService
        from services.notification_service import NotificationService
        from routes.user_routes import UserRoutes
        from routes.post_routes import PostRoutes


        class App:
            """Wire services and routes together."""

            def __init__(self, db):
                self.user_service = UserService(db)
                self.post_service = PostService(db)
                self.comment_service = CommentService(db)
                self.notification_service = NotificationService(db)
                self.user_routes = UserRoutes(self.user_service)
                self.post_routes = PostRoutes(self.post_service)

            def handle_request(self, method, path, request):
                """Simple router."""
                # This is intentionally verbose to create refactoring targets
                if method == "POST" and path == "/api/users/register":
                    return self.user_routes.register(request)
                elif method == "POST" and path == "/api/users/login":
                    return self.user_routes.login(request)
                elif method == "GET" and path.startswith("/api/users/"):
                    request["user_id"] = path.split("/")[-1]
                    return self.user_routes.get_profile(request)
                elif method == "PUT" and path.startswith("/api/users/") and path.endswith("/password"):
                    request["user_id"] = path.split("/")[-2]
                    return self.user_routes.change_password(request)
                elif method == "PUT" and path.startswith("/api/users/"):
                    request["user_id"] = path.split("/")[-1]
                    return self.user_routes.update_profile(request)
                elif method == "GET" and path == "/api/users":
                    return self.user_routes.list_users(request)
                elif method == "POST" and path == "/api/posts":
                    return self.post_routes.create(request)
                elif method == "GET" and path.startswith("/api/posts/") and path.endswith("/search"):
                    return self.post_routes.search(request)
                elif method == "GET" and path.startswith("/api/posts/"):
                    request["post_id"] = path.split("/")[-1]
                    return self.post_routes.get(request)
                elif method == "PUT" and path.startswith("/api/posts/"):
                    request["post_id"] = path.split("/")[-1]
                    return self.post_routes.update(request)
                elif method == "POST" and path.endswith("/publish"):
                    request["post_id"] = path.split("/")[-2]
                    return self.post_routes.publish(request)
                elif method == "POST" and path.endswith("/like"):
                    request["post_id"] = path.split("/")[-2]
                    return self.post_routes.like(request)
                elif method == "DELETE" and path.startswith("/api/posts/"):
                    request["post_id"] = path.split("/")[-1]
                    return self.post_routes.delete(request)
                elif method == "GET" and path == "/api/posts":
                    return self.post_routes.list_posts(request)
                else:
                    return {"status": 404, "body": {"error": "Not found"}}
    '''))

    # Count what we generated
    py_files = list(target.rglob("*.py"))
    total_lines = sum(len(f.read_text().splitlines()) for f in py_files)
    print(f"generated {len(py_files)} files, {total_lines} lines in {target}")


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(DEFAULT_TARGET)
    generate(target)
