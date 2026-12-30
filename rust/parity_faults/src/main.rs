//! `parity_faults <crate/src> <copy/src> <skip.txt> <faults.tsv> <file>...`: the engine's sources with every deliberate
//! fault compiled in, one switched on at run time (`fault.rs`, scripts/parity_faults.py). Only ever run on a scratch
//! copy of the crate.
//!
//! The faults, each one small enough to be a slip of the pen:
//! - a comparison that takes the equal case or leaves it (`<` and `<=`, `>` and `>=`),
//! - a condition's part forgotten (`a && b` as `a`, or `b`), an `if` always or never taken,
//! - `+` for `-` and back, a whole number one too many, a range one too short, a named constant one too many,
//! - `min` for `max`, `floor` for `ceil`, a value cast to a whole number one too many,
//! - a statement forgotten (a call, an assignment).
//!
//! `skip.txt`: the sites left as they are (one id a line: those the compiler refused). Every site keeps its id.

use std::fmt::Write as _;
use syn::spanned::Spanned;
use syn::visit::{self, Visit};

struct Site {
    start: usize,
    end: usize,
    line: usize,
    function: String,
    /// What each fault makes of the text.
    alts: Vec<(&'static str, String)>,
    statement: bool,
    id: usize,
}

struct Finder<'a> {
    text: &'a str,
    function: Vec<String>,
    sites: Vec<Site>,
    in_const: usize,
}

fn is_test(attrs: &[syn::Attribute]) -> bool {
    attrs.iter().any(|a| {
        let t = quote::quote!(#a).to_string().replace(' ', "");
        t.contains("cfg(test)") || t.contains("#[test]")
    })
}

impl Finder<'_> {
    fn of(&self, x: &impl Spanned) -> &str {
        &self.text[x.span().byte_range()]
    }

    fn add(&mut self, x: &impl Spanned, statement: bool, alts: Vec<(&'static str, String)>) {
        if self.in_const > 0 || alts.is_empty() {
            return;
        }
        let r = x.span().byte_range();
        self.sites.push(Site { start: r.start, end: r.end, line: x.span().start().line, function: self.function.join("::"), alts,
                               statement, id: 0 });
    }

    fn condition(&mut self, cond: &syn::Expr) {
        if !matches!(cond, syn::Expr::Let(_)) && !quote::quote!(#cond).to_string().contains("let ") {
            self.add(cond, false, vec![("if always", "true".into()), ("if never", "false".into())]);
        }
    }
}

impl<'ast> Visit<'ast> for Finder<'_> {
    fn visit_item_mod(&mut self, m: &'ast syn::ItemMod) {
        if !is_test(&m.attrs) {
            visit::visit_item_mod(self, m);
        }
    }

    fn visit_item_fn(&mut self, f: &'ast syn::ItemFn) {
        if is_test(&f.attrs) || f.sig.constness.is_some() {
            return;
        }
        self.function.push(f.sig.ident.to_string());
        visit::visit_item_fn(self, f);
        self.function.pop();
    }

    fn visit_impl_item_fn(&mut self, f: &'ast syn::ImplItemFn) {
        if is_test(&f.attrs) || f.sig.constness.is_some() {
            return;
        }
        self.function.push(f.sig.ident.to_string());
        visit::visit_impl_item_fn(self, f);
        self.function.pop();
    }

    fn visit_item_impl(&mut self, i: &'ast syn::ItemImpl) {
        let ty = &i.self_ty;
        self.function.push(quote::quote!(#ty).to_string().split(['<', ' ']).next().unwrap_or("").to_string());
        visit::visit_item_impl(self, i);
        self.function.pop();
    }

    fn visit_item_const(&mut self, _: &'ast syn::ItemConst) {}
    fn visit_item_static(&mut self, _: &'ast syn::ItemStatic) {}
    fn visit_type(&mut self, _: &'ast syn::Type) {}
    fn visit_pat(&mut self, _: &'ast syn::Pat) {}
    fn visit_attribute(&mut self, _: &'ast syn::Attribute) {}

    fn visit_expr_repeat(&mut self, r: &'ast syn::ExprRepeat) {
        self.visit_expr(&r.expr);
        if !matches!(&*r.len, syn::Expr::Lit(_)) {
            return;
        }
        self.in_const += 1;
        self.visit_expr(&r.len);
        self.in_const -= 1;
    }

    fn visit_stmt(&mut self, s: &'ast syn::Stmt) {
        if let syn::Stmt::Expr(e, Some(_)) = s {
            let attrs = matches!(e, syn::Expr::Call(_) | syn::Expr::MethodCall(_) | syn::Expr::Assign(_))
                || matches!(e, syn::Expr::Binary(b) if matches!(b.op, syn::BinOp::AddAssign(_) | syn::BinOp::SubAssign(_)
                    | syn::BinOp::BitOrAssign(_) | syn::BinOp::BitAndAssign(_) | syn::BinOp::ShlAssign(_) | syn::BinOp::ShrAssign(_)));
            if attrs {
                self.add(s, true, vec![("statement forgotten", "{}".into())]);
            }
        }
        // cfg'd statements (the tests' counters) are left alone
        if let syn::Stmt::Expr(e, _) = s {
            if quote::quote!(#e).to_string().starts_with("# [cfg") {
                return;
            }
        }
        visit::visit_stmt(self, s);
    }

    fn visit_expr_if(&mut self, i: &'ast syn::ExprIf) {
        self.condition(&i.cond);
        visit::visit_expr_if(self, i);
    }

    fn visit_expr_binary(&mut self, b: &'ast syn::ExprBinary) {
        use syn::BinOp::*;
        let (l, r) = (self.of(&b.left).to_string(), self.of(&b.right).to_string());
        let with = |op: &str| format!("({l}) {op} ({r})");
        let alts: Vec<(&'static str, String)> = match b.op {
            Lt(_) => vec![("< as <=", with("<="))],
            Le(_) => vec![("<= as <", with("<"))],
            Gt(_) => vec![("> as >=", with(">="))],
            Ge(_) => vec![(">= as >", with(">"))],
            And(_) if !quote::quote!(#b).to_string().contains("let ") => vec![("&& left only", l.clone()), ("&& right only", r.clone())],
            Or(_) => vec![("|| left only", l.clone()), ("|| right only", r.clone())],
            Add(_) => vec![("+ as -", with("-"))],
            Sub(_) => vec![("- as +", with("+"))],
            _ => vec![],
        };
        self.add(b, false, alts);
        visit::visit_expr_binary(self, b);
    }

    fn visit_expr_range(&mut self, r: &'ast syn::ExprRange) {
        if let Some(e) = &r.end {
            let t = self.of(&**e).to_string();
            if !matches!(&**e, syn::Expr::Lit(_)) {
                self.add(&**e, false, vec![("range one short", format!("crate::fault::less({t})"))]);
            }
        }
        visit::visit_expr_range(self, r);
    }

    fn visit_expr_lit(&mut self, l: &'ast syn::ExprLit) {
        if let syn::Lit::Int(_) = &l.lit {
            let t = self.of(l).to_string();
            self.add(l, false, vec![("one more", format!("crate::fault::more({t})"))]);
        }
    }

    fn visit_expr_path(&mut self, p: &'ast syn::ExprPath) {
        let name = p.path.segments.last().map(|s| s.ident.to_string()).unwrap_or_default();
        if name.len() > 1 && name.chars().all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
            && !matches!(name.as_str(), "MAX" | "MIN" | "UNREACHED" | "NONE" | "NAN" | "INFINITY")
        {
            let t = self.of(p).to_string();
            self.add(p, false, vec![("constant one more", format!("crate::fault::more({t})"))]);
        }
    }

    fn visit_expr_cast(&mut self, c: &'ast syn::ExprCast) {
        let ty = &c.ty;
        if matches!(&*c.expr, syn::Expr::Paren(_) | syn::Expr::MethodCall(_)) && quote::quote!(#ty).to_string() == "i32" {
            let t = self.of(c).to_string();
            self.add(c, false, vec![("cast one more", format!("crate::fault::more({t})"))]);
        }
        visit::visit_expr_cast(self, c);
    }

    fn visit_expr_method_call(&mut self, m: &'ast syn::ExprMethodCall) {
        let other = match m.method.to_string().as_str() {
            "min" if m.args.len() == 1 => Some(("min as max", "max")),
            "max" if m.args.len() == 1 => Some(("max as min", "min")),
            "floor" => Some(("floor as ceil", "ceil")),
            "ceil" => Some(("ceil as floor", "floor")),
            _ => None,
        };
        if let Some((kind, name)) = other {
            let all = m.span().byte_range();
            let at = m.method.span().byte_range();
            let t = format!("{}{name}{}", &self.text[all.start..at.start], &self.text[at.end..all.end]);
            self.add(m, false, vec![(kind, t)]);
        }
        visit::visit_expr_method_call(self, m);
    }
}

/// `text[a..b]` with the sites `s` (sorted, nested) switched in. `out`: the text so far, `spans`: where each site landed.
fn render(text: &str, a: usize, b: usize, s: &[Site], out: &mut String, spans: &mut Vec<(usize, usize, usize)>) {
    let mut at = a;
    let mut i = 0;
    while i < s.len() {
        let x = &s[i];
        let mut j = i + 1;
        while j < s.len() && s[j].start < x.end {
            j += 1;
        }
        out.push_str(&text[at..x.start]);
        let from = out.len();
        let body = &s[i + 1..j];
        if x.statement {
            write!(out, "if crate::fault::at({}, 1) == 0 {{ ", x.id).unwrap();
            render(text, x.start, x.end, body, out, spans);
            out.push_str(" }");
        } else {
            write!(out, "(match crate::fault::at({}, {}) {{ 0 => {{ ", x.id, x.alts.len()).unwrap();
            render(text, x.start, x.end, body, out, spans);
            out.push_str(" }");
            for (k, (_, alt)) in x.alts.iter().enumerate() {
                if k + 1 == x.alts.len() {
                    write!(out, ", _ => {{ {alt} }}").unwrap();
                } else {
                    write!(out, ", {} => {{ {alt} }}", k + 1).unwrap();
                }
            }
            out.push_str(" })");
        }
        spans.push((x.id, from, out.len()));
        at = x.end;
        i = j;
    }
    out.push_str(&text[at..b]);
}

fn main() {
    let a: Vec<String> = std::env::args().skip(1).collect();
    let [src, dst, skip, tsv, files @ ..] = a.as_slice() else { panic!("usage: see the source") };
    let skipped: std::collections::HashSet<usize> =
        std::fs::read_to_string(skip).unwrap_or_default().lines().filter_map(|l| l.trim().parse().ok()).collect();
    let mut table = String::from("id\tsite\tkind\tfile\tline\tfunction\tbefore\tafter\tout_start\tout_end\n");
    let mut id = 1;
    for file in files {
        let text = std::fs::read_to_string(format!("{src}/{file}")).expect("a source file");
        let tree = syn::parse_file(&text).expect("Rust");
        let mut f = Finder { text: &text, function: vec![], sites: vec![], in_const: 0 };
        f.visit_file(&tree);
        let mut sites = f.sites;
        // outer first; the same text twice (an `if` on one comparison): one site of all their faults
        sites.sort_by_key(|s| (s.start, std::cmp::Reverse(s.end), !s.statement));
        let mut merged: Vec<Site> = Vec::new();
        for s in sites {
            match merged.last_mut() {
                Some(m) if m.start == s.start && m.end == s.end && !m.statement => m.alts.extend(s.alts),
                _ => merged.push(s),
            }
        }
        for s in &mut merged {
            s.id = id;
            id += s.alts.len();
        }
        let sites: Vec<Site> = merged.into_iter().filter(|s| !skipped.contains(&s.id)).collect();
        let (mut out, mut spans) = (String::new(), Vec::new());
        render(&text, 0, text.len(), &sites, &mut out, &mut spans);
        std::fs::write(format!("{dst}/{file}"), out).expect("written");
        let one = |t: &str| t.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(160).collect::<String>();
        for s in &sites {
            let &(_, o0, o1) = spans.iter().find(|x| x.0 == s.id).unwrap();
            for (k, (kind, alt)) in s.alts.iter().enumerate() {
                writeln!(table, "{}\t{}\t{kind}\t{file}\t{}\t{}\t{}\t{}\t{o0}\t{o1}", s.id + k, s.id, s.line, s.function,
                         one(&text[s.start..s.end]), one(alt)).unwrap();
            }
        }
    }
    std::fs::write(tsv, table).expect("written");
}
