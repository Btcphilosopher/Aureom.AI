//! Hands jobs to workers on any number of machines.
//!
//! [`scheduler`] decides, without knowing about sockets or clocks. [`server`] connects it to the network, and
//! [`protocol`] is what both sides say: one JSON object per line.

pub mod protocol;
pub mod scheduler;
pub mod server;
